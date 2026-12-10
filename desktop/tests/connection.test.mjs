import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { testConnection } from '../dist/connection.js';

test('当前表单凭据用于一次限时探测，成功和失败均不保存凭据', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'aifs-probe-'));
  t.after(() => rm(dir, {recursive:true, force:true}));
  let status = 200, reply = {choices:[{message:{content:'好'}}]};
  const requests = [];
  const server = createServer(async (req, res) => {
    let body = '';
    for await (const chunk of req) body += chunk;
    requests.push([req.url, req.headers.authorization, JSON.parse(body)]);
    res.writeHead(status, {'Content-Type':'application/json'}).end(JSON.stringify(reply));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise(resolve => server.close(resolve)));
  const form = {provider:'custom', baseURL:'http://127.0.0.1:' + server.address().port + '/v1', model:'local', visionModel:'', apiKey:'only-for-test'};
  const ok = await testConnection(dir, form);
  assert.equal(ok.ok, true);
  assert.ok(ok.latencyMs >= 0);
  assert.match(ok.message, /毫秒/);
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], '/v1/chat/completions');
  assert.equal(requests[0][1], 'Bearer only-for-test');
  assert.equal(requests[0][2].model, 'local');
  assert.equal(requests[0][2].messages.length, 1);
  for (const [http, payload, expected] of [
    [401, {}, /鉴权/], [403, {}, /鉴权/], [404, {}, /模型/],
    [400, {error:{code:'model_not_found'}}, /模型/], [503, {}, /503/], [200, {}, /响应/]
  ]) {
    status = http; reply = payload;
    const failure = await testConnection(dir, form);
    assert.equal(failure.ok, false);
    assert.match(failure.message, expected);
  }
  assert.match((await testConnection(dir, {...form, baseURL:'http://127.0.0.1:0'})).message, /网络/);
  assert.match((await testConnection(dir, {...form, apiKey:''})).message, /API Key/);
  assert.deepEqual(await readdir(dir), []);
});
