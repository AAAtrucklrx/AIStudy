import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import JSZip from 'jszip';
import { downloadBook } from '../dist/catalog.js';
import { listBooks } from '../dist/library.js';
import { checkRelease, listBookUpdates, updateInstalledBook, validatedReleaseURL } from '../dist/update.js';

async function starry(t, respond) {
  const server = createServer(respond);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const base = 'http://127.0.0.1:' + server.address().port;
  const previous = process.env.AIFS_STARRY_BASE_URL;
  process.env.AIFS_STARRY_BASE_URL = base;
  t.after(async () => {
    if (previous === undefined) delete process.env.AIFS_STARRY_BASE_URL;
    else process.env.AIFS_STARRY_BASE_URL = previous;
    await new Promise(resolve => server.close(resolve));
  });
  return base;
}

test('latest.json selects the installation format and compares semantic releases', async t => {
  let version = '1.10.0-rc.10+build.1';
  const base = await starry(t, (req, res) => {
    assert.equal(req.url, '/releases/latest.json');
    res.end(JSON.stringify({ version, artifacts: ['linux-appimage','win-nsis','linux-deb'].map(platform =>
      ({ platform, url: 'releases/' + version + '/' + platform })) }));
  });
  for (const [platform, image, expected] of [['win32',false,'win-nsis'],['linux',true,'linux-appimage'],['linux',false,'linux-deb']]) {
    const result = await checkRelease('1.10.0-rc.9', platform, image);
    assert.equal(result.platform, expected);
    assert.equal(result.url, base + '/releases/' + version + '/' + expected);
  }
  assert.equal(await checkRelease('1.10.0', 'linux'), null);
  assert.equal(await checkRelease('1.10.0-rc.10+other', 'linux'), null);
  assert.equal(await checkRelease('1.9.0', 'darwin'), null);
  version = '2.0.0';
  assert.equal((await checkRelease('2.0.0-rc.1','linux')).version, version);
  version = '1.0.0-beta';
  assert.equal((await checkRelease('1.0.0-alpha.1','linux')).version, version);
  assert.equal(await checkRelease('1.0.0-beta.1','linux'), null);
  for (version of ['1.010.0', '1.10.0-rc.01', null]) assert.equal(await checkRelease('0.1.0','linux'), null);
});

test('existing Windows x64 releases remain available when an NSIS artifact is absent', async t => {
  const base = await starry(t, (_,res) => res.end(JSON.stringify({ version:'1.0.0',
    artifacts:[{platform:'win-x64',url:'releases/1.0.0/reader.exe'}] })));
  const result = await checkRelease('0.1.0','win32');
  assert.equal(result?.url, base+'/releases/1.0.0/reader.exe');
});

test('release downloads are confined to the configured Starry origin', async t => {
  const base = await starry(t, (_,res) => res.end(JSON.stringify({ version:'1.0.0',
    artifacts:[{platform:'linux-deb',url:'https://unrelated.invalid/release'}] })));
  assert.equal(validatedReleaseURL('releases/x/file'), base + '/releases/x/file');
  for (const url of ['//other.example/release','javascript:alert(1)',base.replace('://','://user@'),base.replace('127.0.0.1','localhost')]) {
    assert.throws(() => validatedReleaseURL(url), /地址/);
  }
  assert.equal(await checkRelease('0.1.0','linux'), null);
});

test('shelf compares real installed chapters, resumes partial updates, and avoids older versions', async t => {
  const home = await mkdtemp(join(tmpdir(), 'aifs-update-'));
  t.after(() => rm(home,{recursive:true,force:true}));
  const archives = {};
  for (const id of ['CH01','CH02']) {
    const zip = new JSZip();
    zip.file(id+'/index.html','<html></html>');
    zip.file(id+'/data/data.js','window.__DATA__ = '+JSON.stringify({ book:'alg', tree:[{id}], units:{} }));
    archives[id] = await zip.generateAsync({type:'nodebuffer'});
  }
  const sha = data => createHash('sha256').update(data).digest('hex');
  const book = { id:'alg', title:'代数', version:'v1', chapters:[] };
  const chapter = id => ({id,title:id,url:id+'.zip',sha256:sha(archives[id])});
  book.chapters.push(chapter('CH01'));
  let broken = '';
  const fetched = [];
  const base = await starry(t, (req,res) => {
    if (req.url === '/catalog.json') return res.end(JSON.stringify({books:[book]}));
    const id = req.url.slice(1,-4);
    fetched.push(id);
    res.end(broken === id ? 'bad' : archives[id]);
  });
  await downloadBook(home, base+'/catalog.json', 'alg', 'CH01');
  assert.deepEqual(await listBookUpdates(home), []);
  book.chapters.push(chapter('CH02'));
  assert.deepEqual(await listBookUpdates(home), ['alg']);
  await updateInstalledBook(home,'alg');
  assert.deepEqual(fetched, ['CH01','CH02']);
  book.version = 'v10';
  broken = 'CH02';
  await assert.rejects(updateInstalledBook(home,'alg'), /SHA-256/);
  assert.deepEqual(await listBookUpdates(home), ['alg']);
  broken = '';
  await updateInstalledBook(home,'alg');
  assert.deepEqual(fetched, ['CH01','CH02','CH01','CH02','CH02']);
  assert.equal((await listBooks(home))[0].latest,'v10');
  for (const older of ['v1','v2']) {
    book.version = older;
    assert.deepEqual(await listBookUpdates(home), []);
    await updateInstalledBook(home,'alg');
    assert.equal((await listBooks(home))[0].latest,'v10');
  }
  book.version = 'edition-spring';
  book.archive = {url:'CH01.zip',sha256:sha(archives.CH01)};
  book.chapters = [];
  await updateInstalledBook(home,'alg');
  assert.equal((await listBooks(home))[0].latest,'edition-spring');
  assert.deepEqual(await listBookUpdates(home), []);
});
