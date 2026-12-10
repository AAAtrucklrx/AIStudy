import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';

const question = '如何理解本节的公式？';
const renamed = '本节公式与原文';
const model = 'starry-e2e-replay';
const key = 'local-fixture-only';
const code = 'const result = 1 + 1;';
const toolName = 'get_reader_context';
const unconfirmed = 'aifs://unit/unread-unit';

export async function replayModel({prompt = question, reply} = {}) {
  const calls = [];
  let error;
  const server = createServer(async (req,res) => {
    try {
      assert.equal(req.method, 'POST');
      assert.equal(req.url, '/v1/chat/completions');
      assert.equal(req.headers.authorization, 'Bearer ' + key);
      let body = '';
      for await (const chunk of req) body += chunk;
      const request = JSON.parse(body);
      assert.equal(request.model, model);
      assert.equal(request.stream, true);
      const previous = request.messages.at(-1);
      const first = calls.length === 0;
      calls.push(previous.role);
      let delta;
      if (first) {
        assert.equal(previous.content, prompt);
        assert.ok(request.tools.some(tool => tool.function.name === toolName));
        delta = {role:'assistant',tool_calls:[{index:0,id:'reader-position',type:'function',function:{name:toolName,arguments:'{}'}}]};
      } else {
        assert.equal(previous.role, 'tool');
        assert.equal(previous.tool_call_id,'reader-position');
        const context = JSON.parse(previous.content);
        const token = context.blocks?.find(block => block.citation)?.citation || context.citation;
        assert.match(token, /^【B[a-f0-9]+-\d+】$/);
        delta = {role:'assistant',content:reply ? reply(token) : ['## 公式核对','','行内公式 $x+1$。','',
          '| 步骤 | 结果 |','| --- | --- |','| 代入 | 2 |','','```js',code,'```','',token,'','[未核实的示例][unread]','','[unread]: '+unconfirmed].join('\n')};
      }
      res.writeHead(200, {'Content-Type':'text/event-stream'});
      for (const choice of [{delta,finish_reason:null},{delta:{},finish_reason:first ? 'tool_calls' : 'stop'}]) {
        res.write('data: ' + JSON.stringify({id:'fixture-answer',object:'chat.completion.chunk',model,choices:[{index:0,...choice}]})+'\n\n');
      }
      res.end('data: [DONE]\n\n');
    } catch (e) {
      error = e;
      res.writeHead(400,{'Content-Type':'application/json'}).end(JSON.stringify({error:{message:'本地问答夹具收到了意外请求。'}}));
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server,'listening');
  return {baseURL:'http://127.0.0.1:'+server.address().port+'/v1', check() {
    if (error) throw error;
    assert.deepEqual(calls,['user','tool']);
  }, async close() {
    const done = once(server,'close');
    server.close(); server.closeAllConnections();
    await done;
  }};
}

async function drag(page,handle,dx,dy) {
  const box = await handle.boundingBox();
  assert.ok(box);
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  await page.mouse.move(x,y);
  await page.mouse.down();
  await page.mouse.move(x+dx,y+dy,{steps:6});
  await page.mouse.up();
}

function closeTo(value,expected) {
  assert.ok(Math.abs(value-expected) <= 1, '实际位置 '+value+'，预期位置 '+expected);
}
async function checkLayout(page) {
  const panel = page.locator('#chat-panel');
  const initial = await panel.boundingBox();
  await drag(page,panel.locator('h2'),-100,-75);
  const moved = await panel.boundingBox();
  closeTo(moved.x,initial.x-100);
  closeTo(moved.y,initial.y-75);
  await drag(page,panel.locator('[data-edge=se]'),45,32);
  const floating = await panel.boundingBox();
  closeTo(floating.width,moved.width+45);
  closeTo(floating.height,moved.height+32);
  await page.locator('#expand-chat').click();
  const separator = page.locator('#panel-divider');
  await separator.waitFor();
  const before = await panel.boundingBox();
  await drag(page,separator,-50,0);
  const docked = await panel.boundingBox();
  closeTo(docked.width,before.width+50);
  const view = await page.evaluate(() => innerWidth);
  assert.ok(docked.width >= 300 && docked.width <= view * .65 + 1);
  await page.locator('#expand-chat').click();
  await separator.waitFor({state:'hidden'});
  const returned = await panel.boundingBox();
  for (const axis of ['x','y','width','height']) closeTo(returned[axis],floating[axis]);
  return floating;
}

export async function setupModel(page,baseURL) {
  await page.locator('#chat-settings').click();
  const form = page.locator('#settings-form');
  await form.locator('[name=provider]').selectOption('custom');
  await form.locator('[name=apiKey]').fill(key);
  await form.locator('[name=baseURL]').fill(baseURL);
  await form.locator('[name=model]').fill(model);
  await form.locator('[type=submit]').click();
  await page.waitForFunction(() => !document.querySelector('#settings-dialog').open ||
    document.querySelector('#settings-status').textContent);
  assert.equal(await page.locator('#settings-dialog').isVisible(),false,await page.locator('#settings-status').textContent());
}

export async function exerciseChat(app,page) {
  const replay = await replayModel();
  try {
    await page.locator('#pet').click();
    const floating = await checkLayout(page);
    await setupModel(page,replay.baseURL);
    const session = page.locator('#session-select');
    await session.locator('option:checked').waitFor({state:'attached'});
    const first = await session.inputValue();
    await page.locator('#question').fill(question);
    await page.locator('#send-chat').click();
    await page.waitForFunction(() => document.querySelector('.assistant .reply-actions') ||
      (!document.querySelector('#send-chat').disabled && document.querySelector('#chat-status').textContent));
    replay.check();
    const answer = page.locator('.assistant').last();
    const pin = answer.getByRole('button',{name:'贴到白板',exact:true});
    await pin.waitFor();
    assert.equal(await answer.locator('h2').innerText(),'公式核对');
    assert.equal(await answer.locator('table tbody tr td').last().innerText(),'2');
    assert.equal(await answer.locator('.katex annotation').textContent(),'x+1');
    const href = await answer.locator('[data-citation]').first().getAttribute('data-citation');
    assert.equal(await answer.locator('[data-citation="'+unconfirmed+'"]').count(),0);
    assert.match(href,/^aifs:\/\/unit\//);
    await answer.getByRole('button',{name:'复制代码'}).click();
    await answer.getByRole('button',{name:'已复制',exact:true}).waitFor();
    assert.equal(await app.evaluate(({clipboard}) => clipboard.readText()),code);
    await answer.getByRole('button',{name:'复制内容'}).click();
    await page.getByText('已复制回答。',{exact:true}).waitFor();
    const copied = await app.evaluate(({clipboard}) => clipboard.readText());
    assert.match(copied,/^## 公式核对/);
    assert.ok(copied.includes(href));
    await pin.click();
    const card = page.locator('.board-card[data-kind=ai]').last();
    await card.waitFor({state:'attached'});
    assert.equal(await card.locator('[data-citation]').first().getAttribute('data-citation'),href);
    assert.equal(await card.locator('pre code').textContent(),code);

    assert.equal(await session.locator('option:checked').textContent(),question);
    await page.locator('#session-more').click();
    await page.locator('#rename-session').click();
    const dialog = page.locator('dialog[open]');
    await dialog.getByLabel('对话名称').fill(renamed);
    await dialog.getByRole('button',{name:'保存',exact:true}).click();
    await page.waitForFunction(title => document.querySelector('#session-select option:checked')?.textContent === title,renamed);
    await page.locator('#new-session').click();
    await page.waitForFunction(id => document.querySelector('#session-select').value !== id, first);
    assert.equal(await page.locator('.bubble').count(),0);
    await session.selectOption(first);
    await page.locator('.assistant .reply-actions').waitFor();
    assert.equal(await session.locator('option').count(),2);
    assert.equal(await page.locator('.bubble.user').innerText(),question);
    const cardId = await card.getAttribute('data-card-id');
    assert.ok(cardId);
    await page.locator('#close-chat').click();
    console.log('问答验证通过：本地 HTTP/SSE 协议夹具、真实 Electron IPC 和模型适配器，两次请求并执行教材上下文工具。');
    return {first,href,cardId,floating};
  } finally { await replay.close(); }
}

export async function assertChatRestored(page,snapshot) {
  assert.equal((await page.evaluate(() => window.desktop.settings())).hasKey,false);
  await page.locator('#pet').click();
  await page.locator('.assistant .reply-actions').waitFor();
  const session = page.locator('#session-select');
  assert.equal(await session.inputValue(),snapshot.first);
  assert.equal(await session.locator('option:checked').innerText(),renamed);
  assert.equal(await session.locator('option').count(),2);
  assert.equal(await page.locator('.bubble.user').innerText(),question);
  assert.equal(await page.locator('.assistant [data-citation]').first().getAttribute('data-citation'),snapshot.href);
  const bounds = await page.locator('#chat-panel').boundingBox();
  for (const axis of ['x','y','width','height']) closeTo(bounds[axis],snapshot.floating[axis]);
  const card = page.locator('.board-card[data-kind=ai][data-card-id="'+snapshot.cardId+'"]');
  await card.waitFor({state:'attached'});
  assert.equal(await card.locator('[data-citation]').first().getAttribute('data-citation'),snapshot.href);
  assert.equal(await page.locator('.assistant [data-citation="'+unconfirmed+'"], .board-card[data-kind=ai] [data-citation="'+unconfirmed+'"]').count(),0);
  assert.equal(await card.locator('pre code').textContent(),code);
  await page.locator('#close-chat').click();
  console.log('关闭模型服务并移除临时凭据后，恢复了悬浮窗、两份本节会话和带原引用的白板回答。');
}
