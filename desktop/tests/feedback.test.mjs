import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import test from 'node:test';
import { submitFeedback } from '../dist/feedback.js';

test('反馈送往当前 Starry，保留摘录位置并使用应用版本', async t => {
  let status = 201, received;
  const server = createServer(async (req, res) => {
    let body = '';
    for await (const chunk of req) body += chunk;
    received = {path: req.url, method: req.method, body: JSON.parse(body)};
    res.writeHead(status).end(JSON.stringify({id:1}));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise(resolve => server.close(resolve)));
  const base = 'http://127.0.0.1:' + server.address().port;
  const input = {book_id:'math', version:'v1', entry:'CH01', unit_id:'U1', block_id:'B1', selected_text:'摘录', note:'标点重复'};
  await submitFeedback({...input,client_version:'spoofed',apiKey:'irrelevant'}, '0.1.0', base);
  assert.deepEqual(received, {path:'/api/feedback', method:'POST', body:{...input,client_version:'0.1.0'}});
  status = 429;
  await assert.rejects(submitFeedback(input,'0.1.0',base), /频繁/);
  status = 422;
  await assert.rejects(submitFeedback(input,'0.1.0',base), /格式|长度/);
});
