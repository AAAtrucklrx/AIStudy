import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, rename, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import JSZip from 'jszip';
import { importBook, listBooks, parseReaderData, removeBook, finishRemovals } from '../dist/library.js';

async function workspace(t) {
  const dir = await mkdtemp(join(tmpdir(), 'aifs-library-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  return { dir, home: join(dir, 'home') };
}

function chapterFiles(key) {
  const data = { book: 'algebra', display_title: '线性代数', tree: [{ id: key, title: key + ' 向量' }], units: {} };
  return {
    'index.html': '<meta charset="utf-8"><script src="data/data.js"></script>',
    'data/data.js': '/* 本文件由 blocks/render/build.py 生成，别手改 */\nwindow.__DATA__ = ' + JSON.stringify(data) + ';\n',
    'assets/video.mp4': Buffer.from([0, 1, 0, 2]),
  };
}

async function zipChapter(dir, key, prefix = '') {
  const zip = new JSZip();
  for (const [path, data] of Object.entries(chapterFiles(key))) zip.file(prefix + path, data);
  const file = join(dir, key + '.zip');
  await writeFile(file, await zip.generateAsync({ type: 'nodebuffer' }));
  return file;
}

test('目录和包装 ZIP 导入的版本一致，重启能读回书目与媒体字节', async t => {
  const { dir, home } = await workspace(t);
  const root = join(dir, 'render/CH01');
  const files = chapterFiles('CH01');
  for (const subdir of ['assets', 'data']) await mkdir(join(root, subdir), { recursive: true });
  for (const [path, data] of Object.entries(files)) await writeFile(join(root, path), data);
  const book = await importBook(home, join(dir, 'render'));
  assert.equal(book.id, 'algebra');
  assert.equal(book.title, '线性代数');
  assert.equal(book.versions[0].entries[0].key, 'CH01');
  assert.equal(book.versions[0].entries[0].title, 'CH01 向量');
  assert.deepEqual(await readFile(join(home, 'library/books/algebra', book.latest, 'CH01/assets/video.mp4')), files['assets/video.mp4']);
  assert.deepEqual(await importBook(home, root), book);
  assert.deepEqual(await importBook(home, await zipChapter(dir, 'CH01', '教材/CH01/')), book);
  assert.deepEqual(await importBook(home, await zipChapter(dir, 'CH01', '教材/')), book);
  assert.deepEqual(await listBooks(home), [book]);
  const manifest = JSON.parse(await readFile(join(home, 'library/books/algebra/book.json'), 'utf8'));
  assert.deepEqual(manifest, book);
});

test('同一版本按章追加，错误章节、冲突或篡改不能替换已安装文件', async t => {
  const { dir, home } = await workspace(t);
  const first = await zipChapter(dir,'CH01');
  const second = await zipChapter(dir,'CH02','download/CH02/');
  const opts = { bookId:'algebra',version:'v1' };
  const initial = await importBook(home, first, { ...opts, entry:'CH01' });
  await assert.rejects(importBook(home, second, { ...opts, entry:'CH03' }));
  assert.deepEqual(await listBooks(home), [initial]);
  const extended = await importBook(home, second, { ...opts, entry:'CH02' });
  assert.deepEqual(extended.versions[0].entries.map(x=>x.key), ['CH01','CH02']);
  const zip = await JSZip.loadAsync(await readFile(first));
  zip.file('assets/video.mp4','changed');
  await writeFile(first, await zip.generateAsync({type:'nodebuffer'}));
  await assert.rejects(importBook(home, first, { ...opts, entry:'CH01' }));
  assert.deepEqual(await listBooks(home), [extended]);
  assert.deepEqual(await readFile(join(home,'library/books/algebra/v1/CH01/assets/video.mp4')), chapterFiles('CH01')['assets/video.mp4']);
});

test('拒绝 ZIP 路径穿越和目录内的符号链接', async t => {
  const { dir, home } = await workspace(t);
  const zip = new JSZip();
  zip.file('../escape', 'fixture');
  const target = join(dir,'bad.zip');
  await writeFile(target, await zip.generateAsync({type:'nodebuffer'}));
  await assert.rejects(importBook(home,target), /路径/);
  const entry = join(dir,'CH01');
  await mkdir(join(entry,'data'),{recursive:true});
  await writeFile(join(entry,'index.html'),'fixture');
  await writeFile(join(entry,'data/data.js'),chapterFiles('CH01')['data/data.js']);
  await symlink(target, join(entry,'link'));
  await assert.rejects(importBook(home,entry), /链接/);
  assert.deepEqual(await listBooks(home), []);
});

test('data.js 只读取 JSON 赋值并拒绝额外代码', () => {
  assert.equal(parseReaderData(chapterFiles('CH01')['data/data.js']).book,'algebra');
  assert.throws(()=>parseReaderData('window.__DATA__ = {}; extra()'));
  assert.throws(()=>parseReaderData('other = {"book":"x"};'));
});

test('移除教材需确认；取消保留原件，确认只清理该书和其课件', async t => {
  const { dir, home } = await workspace(t);
  const source = await zipChapter(dir,'CH01');
  const book = await importBook(home,source);
  const sandbox = join(home,'workspaces',book.id);
  await mkdir(sandbox,{recursive:true});
  await writeFile(join(sandbox,'upload.txt'),'当前书的上传');
  const other=join(dir,'other-book');
  await mkdir(join(other,'data'),{recursive:true});
  await writeFile(join(other,'index.html'),'<html>');
  await writeFile(join(other,'data/data.js'),'window.__DATA__={"book":"other","units":{}};');
  const otherBook=await importBook(home,other);
  const otherWorkspace=join(home,'workspaces',otherBook.id);
  await mkdir(otherWorkspace,{recursive:true});
  await writeFile(join(otherWorkspace,'keep'),'keep');
  assert.equal(await removeBook(home,book.id,async target=>{assert.deepEqual(target,book); return false;}),false);
  assert.equal(await readFile(join(sandbox,'upload.txt'),'utf8'),'当前书的上传');
  assert.deepEqual(await listBooks(home),[book,otherBook]);
  await assert.rejects(removeBook(home,'../other',async()=>true));
  assert.equal(await removeBook(home,book.id,async()=>true),true);
  assert.deepEqual(await listBooks(home),[otherBook]);
  await assert.rejects(readFile(join(sandbox,'upload.txt')),{code:'ENOENT'});
  assert.equal(await readFile(join(otherWorkspace,'keep'),'utf8'),'keep');
});

test('异常沙盒路径拒绝删除；并发的重新导入在删除提交之后完成', async t => {
  const { dir, home } = await workspace(t);
  const source = await zipChapter(dir,'CH01');
  const book=await importBook(home,source);
  const workspaces=join(home,'workspaces');
  await mkdir(workspaces);
  await symlink(dir,join(workspaces,book.id));
  await assert.rejects(removeBook(home,book.id,async()=>true),/链接|路径/);
  assert.deepEqual(await listBooks(home),[book]);
  await rm(join(workspaces,book.id));
  const [deleted,imported]=await Promise.all([removeBook(home,book.id,async()=>true),importBook(home,source)]);
  assert.equal(deleted,true);
  assert.deepEqual(await listBooks(home),[imported]);
});


test('重启后继续完成已确认的移除', async t => {
  const {dir,home}=await workspace(t);
  const book=await importBook(home,await zipChapter(dir,'CH01'));
  const stage=join(home,'library','.removing',book.id);
  const workspaceDir=join(home,'workspaces',book.id);
  await mkdir(stage,{recursive:true});
  await mkdir(workspaceDir,{recursive:true});
  await writeFile(join(workspaceDir,'upload.txt'),'temporary upload');
  await rename(join(home,'library/books',book.id),join(stage,'book'));
  await finishRemovals(home);
  assert.deepEqual(await listBooks(home),[]);
  await assert.rejects(readFile(join(workspaceDir,'upload.txt')),{code:'ENOENT'});
  await assert.rejects(readFile(join(stage,'book/book.json')),{code:'ENOENT'});
});
