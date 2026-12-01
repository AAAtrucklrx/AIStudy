import { Context } from '@deepseek-ai/cordis';
import Llm, { BlockAssembler, createAssistantMessage, createSystemMessage, createToolResultMessage, createUserMessage } from '@deepseek-ai/dsh-llm';
import * as pi from '@deepseek-ai/dsh-llm-pi-ai';
import { createLaunchEnvironmentSnapshot } from '@deepseek-ai/dsh-launch-environment';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import Tools, { validateJsonSchemaValue } from '@deepseek-ai/dsh-tools';
import { readFile, realpath } from 'node:fs/promises';
import { basename, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';

const textBlocks = text => [{ type: 'text', text }];

export async function runCompanion({ apiKey, baseURL, model, messages, tools = [], onText, onTool, workspace, needsEvidence, signal }) {
  if (!apiKey?.trim() || !baseURL?.trim() || !model?.trim()) throw new Error('请在设置中填写 API Key、Base URL 和模型名。');
  const provider = new URL(baseURL).hostname === 'api.deepseek.com' ? 'deepseek' : 'aifs-byok';
  const source = { provider, model };
  const history = messages.map(({ role, content }) => {
    if (role === 'system') return createSystemMessage(content);
    if (role === 'assistant') return createAssistantMessage({ source, content: textBlocks(content) });
    if (role !== 'user') throw new Error('不支持的对话角色。');
    return createUserMessage({ source: { kind: 'user' }, content: textBlocks(content) });
  });
  const ctx = new Context();
  try {
    ctx.provide('launchEnvironment', createLaunchEnvironmentSnapshot([{ source: 'process', values: { AIFS_BYOK: apiKey } }]));
    await ctx.plugin(Llm);
    if (workspace) {
      const { default: LocalAttachments } = await import('@deepseek-ai/dsh-attachment-local');
      await ctx.plugin(LocalAttachments, { dshHome: join(workspace, 'model-cache') });
    }
    await ctx.plugin(pi, { providers: { [provider]: {
      api: 'openai-completions', apiKeyEnv: 'AIFS_BYOK', baseURL, models: [{ id: model, ...(workspace && { input: ['text', 'image'] }) }]
    } } });
    await ctx.plugin(SystemPrompt);
    await ctx.plugin(Tools);
    await ctx.plugin({ name: 'aifs-companion', inject: ['tools'], apply(child) {
      for (const tool of tools) child.tools.register({ ...tool, output: {
        schema: {}, render: result => textBlocks(JSON.stringify(result))
      } });
    } });
    for (let round = 0; round < 12; round++) {
      signal?.throwIfAborted();
      const need = needsEvidence?.();
      const schemas = ctx.tools.schemas().filter(tool => !need || need.tools.includes(tool.name));
      const prepared = await ctx.llm.prepareCall(source, signal);
      const assembly = new BlockAssembler();
      let finish;
      for await (const chunk of prepared.stream({ ...prepared.config, messages: history, tools: schemas, signal })) {
        assembly.push(chunk);
        if (chunk.type === 'text-delta' && !need) onText?.(chunk.text);
        if (chunk.type === 'finish') finish = chunk.reason;
      }
      signal?.throwIfAborted();
      if (!finish) throw new Error('模型响应提前中断。');
      if (finish.kind !== 'stop' && finish.kind !== 'tool-calls') {
        const failure = finish.failure;
        if (failure?.code === 'AUTH') {
          const status = failure.status || /^(401|403)\b/.exec(failure.message)?.[1];
          throw new Error('模型服务拒绝认证'+(status ? '（HTTP '+status+'）' : '')+'，请检查 API Key 和 Base URL。');
        }
        if (failure?.code === 'TRANSPORT') {
          const reason = /\b(ECONNREFUSED|ENOTFOUND|ETIMEDOUT|ECONNRESET)\b/.exec(failure.message)?.[1];
          throw new Error('模型服务连接失败'+(reason ? '（'+reason+'）' : '')+'，请检查网络、Base URL 和服务运行状态。');
        }
        throw new Error('模型调用未完成：' + (failure?.message ?? finish.kind));
      }
      const assistant = assembly.message({ ...source, replayState: assembly.replayState });
      history.push(assistant);
      if (finish.kind === 'stop') {
        if (need) {
          history.push(createSystemMessage('刚才的草稿暂不展示。仍缺少资料：' + need.instruction +
            ' 下一步请直接发起这些工具调用；收到工具返回后再回答学生。'));
          continue;
        }
        const answer = assistant.content.filter(part => part.type === 'text').map(part => part.text).join('');
        if (!answer.trim()) throw new Error('模型未返回回答正文。');
        return answer;
      }
      const calls = assistant.content.filter(part => part.type === 'tool-call');
      if (!calls.length) throw new Error('模型请求工具但未提供调用参数。');
      for (const call of calls) {
        signal?.throwIfAborted();
        if (need && !need.tools.includes(call.name)) {
          history.push(createToolResultMessage({ callId: call.id, isError:true, content:textBlocks(need.instruction) }));
          continue;
        }
        const tool = ctx.tools.executable(call.name);
        if (!tool) throw new Error('未注册的阅读工具：' + call.name);
        const args = JSON.parse(call.arguments);
        const errors = validateJsonSchemaValue(tool.parameters, args);
        if (errors.length) throw new Error('阅读工具参数有误：' + errors.join('，'));
        onTool?.(call.name);
        const result = await tool.execute(args, { signal });
        const blocks = tool.output.render(result);
        if (workspace && tool.imageFiles) {
          const uploads = await realpath(join(workspace, 'uploads'));
          for (const image of tool.imageFiles(result)) {
            signal?.throwIfAborted();
            const file = await realpath(resolve(uploads, image));
            const within = relative(uploads, file);
            if (!within || within === '..' || within.startsWith('..' + sep) || isAbsolute(within)) {
              throw new Error('课件图片超出本书上传目录。');
            }
            const mediaType = { '.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.webp':'image/webp', '.gif':'image/gif' }[extname(file).toLowerCase()];
            if (!mediaType) throw new Error('此课件图片格式不能用于视觉模型。');
            const attachment = await ctx.attachments.saveImage({ data: await readFile(file), mediaType, name: basename(file) });
            blocks.push({ type:'image', attachment });
          }
        }
        history.push(createToolResultMessage({ callId: call.id, isError: false, content: blocks }));
      }
    }
    const missing = needsEvidence?.();
    throw new Error(missing ? '模型达到调用上限，仍缺少资料：' + missing.instruction : '本次工具调用次数已达上限，请缩小提问范围。');
  } finally {
    await ctx.fiber.dispose();
  }
}
