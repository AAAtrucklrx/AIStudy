import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { _electron } from 'playwright-core';
import electron from 'electron';

const source = process.argv[2];
if (!source) throw Error('请传入一个可导入的教材目录。');
const profile = await mkdtemp(join(tmpdir(), 'aifs-errors-'));
const closedStream = Promise.withResolvers();
let mode = 'refused';
let requests = 0;
const server = createServer(async (req,res) => {
  for await (const _chunk of req) { /* consume the actual provider request */ }
  requests++;
  if (mode === 'refused') {
    res.writeHead(401, {'content-type':'application/json'}).end(JSON.stringify({error:{message:'错误验收用凭据无效'}}));
    return;
  }
  res.writeHead(200, {'content-type':'text/event-stream'});
  function chunk(delta,finish_reason=null) {
    res.write('data: '+JSON.stringify({id:'local-check',model:'reader-test',choices:[{index:0,delta,finish_reason}]})+'\n\n');
  }
  if (mode === 'hanging') {
    res.on('close',() => closedStream.resolve());
    chunk({role:'assistant',content:'正在等待后续数据'});
    return;
  }
  chunk({role:'assistant',content:'连接恢复，已可继续问答。'});
  chunk({},'stop');
  res.end('data: [DONE]\n\n');
});
async function stopServer() {
  if (!server.listening) return;
  const closed = once(server,'close');
  server.close();
  server.closeAllConnections();
  await closed;
}

let app;
try {
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const port = server.address().port;
  const packaged = process.env.AIFS_DESKTOP_EXECUTABLE;
  const args = ['--user-data-dir='+profile];
  if (!packaged) args.push(resolve(import.meta.dirname,'..'));
  app = await _electron.launch({executablePath:packaged||electron,args,chromiumSandbox:true,timeout:30000});
  const page = await app.firstWindow();
  page.setDefaultTimeout(15000);
  await app.evaluate(({dialog},file)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[file]});},resolve(source));
  await page.locator('#import-dir').click();
  await page.locator('.read-action').first().click();
  await page.locator('#pet').click();
  const status = page.locator('#chat-status');
  async function ask(text) {
    await page.locator('#question').fill(text);
    await page.locator('#send-chat').click();
  }
  await ask('检查没有密钥时的提示');
  await page.locator('#key-guide').waitFor();
  assert.match(await status.innerText(),/API Key/);
  assert.equal(requests,0);
  await page.locator('#key-guide').click();
  const form = page.locator('#settings-form');
  await form.locator('select[name=provider]').selectOption('custom');
  await form.locator('[name=apiKey]').fill('error-fixture-only');
  await form.locator('[name=baseURL]').fill('http://127.0.0.1:'+port+'/v1');
  await form.locator('[name=model]').fill('reader-test');
  await form.locator('[type=submit]').click();
  await page.locator('#settings-dialog').waitFor({state:'hidden'});

  await ask('检查无效凭据');
  await page.waitForFunction(()=>document.querySelector('#chat-status').textContent.includes('401'));
  const unauthorized = await status.innerText();
  assert.match(unauthorized,/API Key/);
  mode='hanging';
  await ask('检查中止流式响应');
  await page.locator('.assistant').filter({hasText:'正在等待后续数据'}).waitFor();
  const started = Date.now();
  await page.locator('#stop-chat').click();
  await page.waitForFunction(()=>document.querySelector('#chat-status').textContent.includes('已停止'));
  const abortTimer = AbortSignal.timeout(5000);
  await Promise.race([closedStream.promise,once(abortTimer,'abort').then(()=>{throw Error('取消后上游仍保持响应连接。');})]);
  const abortMs = Date.now()-started;

  await stopServer();
  await ask('检查不可连接的服务');
  await page.waitForFunction(()=>document.querySelector('#chat-status').textContent.includes('连接失败'));
  const offline = await status.innerText();
  assert.match(offline,/Base URL/);
  assert.doesNotMatch(offline,/401|已停止/);
  mode='ok';
  server.listen(port,'127.0.0.1');
  await once(server,'listening');
  await ask('再次提问');
  await page.locator('.assistant').filter({hasText:'连接恢复，已可继续问答。'}).waitFor();
  await page.locator('#stop-chat').waitFor({state:'hidden'});
  assert.equal(await status.textContent(),'');
  console.log(JSON.stringify({missingKeyGuide:true,unauthorized,upstreamClosed:true,abortMs,offline,recovered:true}));
} finally {
  await app?.close();
  await stopServer();
  await rm(profile,{recursive:true,force:true});
}
