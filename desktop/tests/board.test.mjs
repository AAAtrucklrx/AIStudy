import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, readdir, rename, symlink, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import JSZip from 'jszip';
import { loadBoard, saveBoard, saveBoardImage, readBoardImage, exportBoards, importBoards } from '../dist/board.js';

const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAABHNCSVQICAgIfAhkiAAAAAFzUkdCAK7OHOkAAAALSURBVAiZY2BABwAAEgABb/pjtwAAAABJRU5ErkJggg==';
const note = { id:'c-1', kind:'note', x:100, y:90, w:300, h:200, title:'笔记', markdown:'$x$', createdAt:1, updatedAt:2 };

async function temp(t) {
  const home = await mkdtemp(join(tmpdir(), 'aifs-boards-'));
  t.after(() => rm(home, { recursive:true, force:true }));
  return home;
}

test('整节原子保存；无版本目录，升级保留笔记，失败保留最后一个有效快照', async t => {
  const home = await temp(t);
  const board = await loadBoard(home,'math','U1');
  assert.deepEqual(board,{schemaVersion:1, bookId:'math', unitId:'U1', viewport:{x:0,y:0,scale:1},cards:[],edges:[],strokes:[]});
  board.cards.push(note);
  await saveBoard(home,board);
  const file = join(home,'workspaces/math/boards/U1.json');
  assert.deepEqual(JSON.parse(await readFile(file,'utf8')),board);
  await mkdir(join(home,'library/books/math/v2'),{recursive:true});
  assert.deepEqual(await loadBoard(home,'math','U1'),board);
  await assert.rejects(saveBoard(home,{...board,edges:[{id:'e',from:'c-1',to:'missing'}]}));
  assert.deepEqual(await loadBoard(home,'math','U1'),board);
  const writes = Array.from({length:12},(_,x)=>saveBoard(home,{...board,viewport:{x,y:0,scale:1}}));
  for (let i=0;i<12;i++) assert.equal(JSON.parse(await readFile(file,'utf8')).cards[0].id,note.id);
  await Promise.all(writes);
  assert.equal((await loadBoard(home,'math','U1')).viewport.x,11);
  assert.ok(!(await readdir(join(home,'workspaces/math/boards'))).some(n=>n.endsWith('.tmp')));
});

test('图片单独原子落盘；清理仅移除各节都已删除的图片，保留等待保存的新图片',async t => {
  const home = await temp(t);
  const a=await loadBoard(home,'math','U1'), b=await loadBoard(home,'math','U2');
  const asset=await saveBoardImage(home,'math',png);
  assert.match(asset,/^assets\/[a-z0-9-]+\.png$/);
  assert.equal(await readBoardImage(home,'math',asset),png);
  await assert.rejects(saveBoardImage(home,'math',Buffer.from('not an image')));
  const image = {...note,kind:'image',imageAsset:asset};
  await Promise.all([saveBoard(home,{...a,cards:[image]}),saveBoard(home,{...b,cards:[image]})]);
  const pending = await saveBoardImage(home,'math',Buffer.from(png.split(',')[1],'base64'));
  await saveBoard(home,a);
  assert.equal(await readBoardImage(home,'math',asset),png);
  await saveBoard(home,b);
  await assert.rejects(readBoardImage(home,'math',asset),{code:'ENOENT'});
  assert.equal(await readBoardImage(home,'math',pending),png);
});

test('读写和备份验证所有路径，拒绝符号链接、本地跨书引用和无效板标识',async t => {
  const home=await temp(t), outside=await temp(t);
  for (const id of ['../away','nul','a/b','a\\b','X:','hidden.']) {
    await assert.rejects(loadBoard(home,'math',id));
    await assert.rejects(loadBoard(home,id,'U1'));
  }
  await assert.rejects(readBoardImage(home,'math','../online.png'));
  const a=await loadBoard(home,'math','U1');
  await saveBoard(home,a);
  const boards=join(home,'workspaces/math/boards');
  await symlink(outside,join(boards,'U2.json'));
  await assert.rejects(loadBoard(home,'math','U2'));
  await assert.rejects(saveBoard(home,{...a,unitId:'U2'}));
  await rm(join(boards,'U2.json'));
  await symlink(outside,join(home,'workspaces','alias'));
  await assert.rejects(saveBoardImage(home,'alias',png));
  await assert.rejects(loadBoard(home,'alias','U1'));
  assert.deepEqual(await readdir(outside),[]);
});

test('整书 ZIP 往返保留多节、来源、连线与图片，替换先验证完整备份',async t => {
  const home=await temp(t), dest=await temp(t), file=join(home,'math.zip');
  const a=await loadBoard(home,'math','U1'),b=await loadBoard(home,'math','U2');
  const asset=await saveBoardImage(home,'math',png);
  a.cards=[note,{...note,id:'c-2',kind:'image',imageAsset:asset}];
  a.edges=[{id:'e-1',from:'c-1',to:'c-2',label:'示意'}];
  b.cards=[{...note,kind:'excerpt',source:{entry:'CH01',unitId:'U2',blockId:'b1',quote:'原文'}}];
  await saveBoard(home,a); await saveBoard(home,b); await exportBoards(home,'math',file);
  await saveBoard(dest,await loadBoard(dest,'math','replaced'));
  const side=join(dest,'workspaces/math/sessions'); await mkdir(side); await writeFile(join(side,'keep'),'other');
  await importBoards(dest,'math',file);
  assert.deepEqual(await loadBoard(dest,'math','U1'),a);
  assert.deepEqual(await loadBoard(dest,'math','U2'),b);
  assert.equal(await readBoardImage(dest,'math',asset),png);
  assert.ok(!(await readdir(join(dest,'workspaces/math/boards'))).includes('replaced.json'));
  assert.equal(await readFile(join(side,'keep'),'utf8'),'other');
  await assert.rejects(importBoards(dest,'wrong',file));

  async function replaceWithMatchingHash(zip, name, text) {
    zip.file(name,text);
    const manifest = JSON.parse(await zip.file('manifest.json').async('string'));
    manifest.hashes[name] = createHash('sha256').update(text).digest('hex');
    zip.file('manifest.json',JSON.stringify(manifest));
  }
  for (const change of [
    zip=>zip.file('../outside','bad'),
    zip=>zip.remove('boards/'+asset),
    zip=>zip.file('boards/U1.json','not json'),
    zip=>replaceWithMatchingHash(zip,'boards/U1.json',JSON.stringify({...a,unitId:'another'})),
    zip=>replaceWithMatchingHash(zip,'boards/'+asset,Buffer.from('invalid')),
  ]) {
    const zip=await JSZip.loadAsync(await readFile(file)); await change(zip);
    const invalid=join(home,'invalid.zip'); await writeFile(invalid,await zip.generateAsync({type:'nodebuffer'}));
    await assert.rejects(importBoards(dest,'math',invalid));
    assert.deepEqual(await loadBoard(dest,'math','U1'),a);
    assert.equal(await readBoardImage(dest,'math',asset),png);
  }
});


test('导入中断后优先恢复最后完整的一套白板',async t => {
  const home=await temp(t), a=await loadBoard(home,'math','U1');
  a.cards=[note]; await saveBoard(home,a);
  const book=join(home,'workspaces/math');
  await rename(join(book,'boards'),join(book,'.boards-previous'));
  assert.deepEqual(await loadBoard(home,'math','U1'),a);
  assert.ok(!(await readdir(book)).includes('.boards-previous'));
});
