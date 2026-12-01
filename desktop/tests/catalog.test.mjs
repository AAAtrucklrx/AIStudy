import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, readdir, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import JSZip from 'jszip';
import { downloadBook, getCatalog, parseCatalog } from '../dist/catalog.js';
import { listBooks } from '../dist/library.js';

const sum = data => createHash('sha256').update(data).digest('hex');
const chapter = (id, zip) => {
  zip.file(id + '/index.html', '<html><head></head><body>' + id + '</body></html>');
  zip.file(id + '/data/data.js', 'window.__DATA__ = ' + JSON.stringify({ book:'algebra', tree:[{ id, title:id }], units:{} }) + ';');
};

test('书源接受相对地址，拒绝重复标识、错误哈希、非 HTTP 资源', () => {
  const source = 'https://books.example/source/catalog.json';
  const first = {id:'algebra',title:'线代',version:'v1',archive:{url:'../v1/all.zip',sha256:sum('x')}};
  assert.equal(parseCatalog({books:[first]},source).books[0].archive.url, 'https://books.example/v1/all.zip');
  assert.throws(() => parseCatalog({books:[first,first]},source), /重复/);
  for (const archive of [{url:'bad.zip',sha256:'x'},{url:'file:///host.zip',sha256:sum('x')}]) {
    assert.throws(() => parseCatalog({books:[{...first,archive}]},source));
  }
});

test('按章与整书下载，失败清理临时文件并保留已安装章节', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'aifs-catalog-'));
  t.after(() => rm(dir, { recursive:true, force:true }));
  const zip = new JSZip();
  chapter('CH01',zip);
  const one = await zip.generateAsync({type:'nodebuffer'});
  chapter('CH02',zip);
  const full = await zip.generateAsync({type:'nodebuffer'});
  const book = {id:'algebra',title:'线代',version:'v1',archive:{url:'both.zip',sha256:sum(full)},
    chapters:[{id:'CH01',title:'向量',url:'one.zip',sha256:sum(one)}]};
  let served = one;
  const server = createServer((req,res) => {
    if (req.url === '/catalog.json') { res.writeHead(302,{Location:'/books/catalog.json'}).end(); return; }
    if (req.url === '/books/catalog.json') { res.end(JSON.stringify({books:[book]})); return; }
    if (req.url === '/books/one.zip') { res.end(served); return; }
    if (req.url === '/books/both.zip') { res.end(full); return; }
    res.writeHead(404).end();
  });
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  t.after(() => new Promise(resolve => server.close(resolve)));
  const url = 'http://127.0.0.1:' + server.address().port + '/catalog.json';
  const {books} = await getCatalog(url);
  assert.ok(books[0].chapters[0].url.endsWith('/books/one.zip'));
  const first = await downloadBook(dir,url,'algebra','CH01');
  assert.deepEqual(first.versions[0].entries.map(e => e.key), ['CH01']);
  const path = join(dir,'library/books/algebra/v1/CH01/index.html');
  const html = await readFile(path);
  served = Buffer.from('corrupted download');
  await assert.rejects(downloadBook(dir,url,'algebra','CH01'), /SHA-256/);
  await assert.rejects(downloadBook(dir,url,'algebra','CH03'), /章节/);
  assert.deepEqual(await listBooks(dir),[first]);
  assert.deepEqual(await readFile(path),html);
  assert.ok(!(await readdir(dir,{recursive:true})).some(name => name.endsWith('.tmp')));
  const all = await downloadBook(dir,url,'algebra');
  assert.deepEqual(all.versions[0].entries.map(e => e.key), ['CH01','CH02']);
});
