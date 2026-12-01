import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { request } from 'node:http';
import { startReaderServer } from '../dist/server.js';

test('固定 Origin、书籍和壳资源、视频字节范围以及访问边界', async t => {
  const home = await mkdtemp(join(tmpdir(), 'aifs-serve-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  const chapter = join(home, 'library/books/book/v1/CH01');
  const web = join(home, 'web');
  await Promise.all([mkdir(chapter, { recursive: true }), mkdir(web)]);
  await Promise.all([
    writeFile(join(chapter, '示例.mp4'), '0123456789'),
    writeFile(join(chapter, 'index.html'), '章节'),
    writeFile(join(chapter, 'empty.txt'), ''),
    writeFile(join(web, 'reader.html'), '壳'),
    writeFile(join(web, 'reader.js'), 'script'),
    writeFile(join(home, 'settings.json'), 'private')
  ]);
  const preferred = 42000 + (process.pid % 1000);
  const server = await startReaderServer(home, web, preferred);
  let restarted;
  let second;
  try {
    second = await startReaderServer(home, web, Number(new URL(server.origin).port));
    assert.equal(Number(new URL(second.origin).port), Number(new URL(server.origin).port) + 1);
    await second.close();
    second = undefined;
    await server.close();
    restarted = await startReaderServer(home, web, preferred);
    assert.equal(restarted.origin, server.origin);
    const base = restarted.origin;
    const chapterPath = '/library/book/v1/CH01/';
    const movie = base + chapterPath + encodeURIComponent('示例.mp4');
    for (const [range, status, expected, span] of [
      [null, 200, '0123456789', null], ['bytes=2-5', 206, '2345', 'bytes 2-5/10'],
      ['bytes=7-', 206, '789', 'bytes 7-9/10'], ['bytes=-3', 206, '789', 'bytes 7-9/10'],
      ['bytes=8-20', 206, '89', 'bytes 8-9/10'], ['bytes=10-', 416, '', 'bytes */10'],
      ['bytes=3-2', 416, '', 'bytes */10'], ['bytes=-0', 416, '', 'bytes */10']
    ]) {
      const res = await fetch(movie, { headers: range ? { Range: range } : {} });
      assert.equal(res.status, status, range);
      assert.equal(res.headers.get('accept-ranges'), 'bytes');
      assert.equal(res.headers.get('content-range'), span);
      assert.equal(await res.text(), expected);
      assert.equal(Number(res.headers.get('content-length')), expected.length);
    }
    const head = await fetch(movie, { method: 'HEAD', headers: { Range: 'bytes=2-5' } });
    assert.equal(head.status, 206);
    assert.equal(head.headers.get('content-length'), '4');
    assert.equal(head.headers.get('content-type'), 'video/mp4');
    assert.equal(await head.text(), '');
    const empty = await fetch(base + chapterPath + 'empty.txt', { headers: { Range: 'bytes=0-' } });
    assert.equal(empty.status, 416);
    assert.equal(empty.headers.get('content-range'), 'bytes */0');
    assert.equal(await (await fetch(base + chapterPath)).text(), '章节');
    assert.equal(await (await fetch(base + '/reader.html')).text(), '壳');
    assert.equal(await (await fetch(base + '/reader.js')).text(), 'script');
    assert.equal((await fetch(base + '/settings.json')).status, 404);
    assert.equal((await fetch(base + '/reader.js', { method: 'POST' })).status, 405);
    if (process.platform !== 'win32') {
      await symlink(join(home, 'settings.json'), join(chapter, 'linked.txt'));
      assert.equal((await fetch(base + chapterPath + 'linked.txt')).status, 404);
    }
    // Raw HTTP preserves encoded traversal for server validation.
    async function raw(path, host = new URL(base).host) {
      return new Promise((resolve, reject) => {
        const req = request(base, { path, headers: { Host: host } }, res => { res.resume(); resolve(res.statusCode); });
        req.on('error', reject);
        req.end();
      });
    }
    assert.equal(await raw(chapterPath + '%2e%2e/secret.txt'), 404);
    assert.equal(await raw(chapterPath + '%00.txt'), 404);
    assert.equal(await raw('/reader.js', 'untrusted.test'), 403);
  } finally {
    await second?.close();
    await restarted?.close();
    await server.close();
  }
});
