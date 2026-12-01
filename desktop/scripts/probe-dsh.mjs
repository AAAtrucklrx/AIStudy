import { runCompanion } from '../runtime/companion.mjs';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { pathToFileURL } from 'node:url';

// 本地 HTTP 夹具检验真实适配器发出的两个 SSE 请求及工具结果的关联 ID。
async function replayServer() {
  const requests = [];
  const server = createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    requests.push({ path: req.url, auth: req.headers.authorization, body });
    const toolTurn = requests.length === 1;
    const delta = toolTurn
      ? { role: 'assistant', tool_calls: [{ index: 0, id: 'call-reader', type: 'function', function: { name: 'ping_reader', arguments: '{}' } }] }
      : { role: 'assistant', content: 'reader pong' };
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const choice of [{ delta, finish_reason: null }, { delta: {}, finish_reason: toolTurn ? 'tool_calls' : 'stop' }]) {
      res.write('data: ' + JSON.stringify({ id: 'replay', object: 'chat.completion.chunk', model: body.model, choices: [{ index: 0, ...choice }] }) + '\n\n');
    }
    res.end('data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return { server, requests, baseURL: 'http://127.0.0.1:' + server.address().port + '/v1' };
}

async function probe(live) {
  const replay = live ? undefined : await replayServer();
  const baseURL = replay?.baseURL ?? process.env.DEEPSEEK_BASE_URL ?? 'https://api.deepseek.com';
  const model = live ? (process.env.DEEPSEEK_MODEL ?? 'deepseek-flash') : 'replay-reader';
  let calls = 0;
  let streamed = '';
  try {
    const answer = await runCompanion({
      apiKey: live ? process.env.DEEPSEEK_API_KEY : 'offline-test', baseURL, model,
      messages: [{ role: 'user', content: '请先调用 ping_reader 工具一次，再根据结果仅回复 reader pong。' }],
      tools: [{ name: 'ping_reader', description: '回显阅读器状态。', parameters: { type: 'object', properties: {}, additionalProperties: false },
        execute() { calls++; return { pong: true }; } }],
      onText: text => { streamed += text; }, signal: AbortSignal.timeout(90000)
    });
    assert.equal(calls, 1);
    assert.ok(streamed.includes(answer));
    if (replay) {
      assert.equal(answer, 'reader pong');
      assert.equal(replay.requests.length, 2);
      for (const request of replay.requests) {
        assert.equal(request.path, '/v1/chat/completions');
        assert.equal(request.auth, 'Bearer offline-test');
        assert.equal(request.body.model, model);
      }
      assert.equal(replay.requests[0].body.tools[0].function.name, 'ping_reader');
      const result = replay.requests[1].body.messages.at(-1);
      assert.equal(result.role, 'tool');
      assert.equal(result.tool_call_id, 'call-reader');
      assert.deepEqual(JSON.parse(result.content), { pong: true });
    }
    console.log(JSON.stringify({ mode: live ? 'live' : 'offline-http-replay', model, tool: 'ping_reader', calls, answer }));
  } finally {
    if (replay) await new Promise(resolve => replay.server.close(resolve));
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  probe(process.argv.includes('--live')).catch(error => { console.error(error.message); process.exitCode = 1; });
}
