import assert from 'node:assert/strict';
import test from 'node:test';
import { BoardPersistence } from '../dist/ui/board.js';

const board = unitId => ({bookId:'linear',unitId,cards:[]});
test('flush waits for the last edit queued behind an earlier save and retries failed drafts', async () => {
  const first = Promise.withResolvers(), writing = Promise.withResolvers(), saved = [];
  let fail = false;
  const persistence = new BoardPersistence(async snapshot => {
    const copy = structuredClone(snapshot);
    writing.resolve(); await first.promise;
    if (fail) throw Error('磁盘已满');
    saved.push(copy);
  },()=>{});
  const doc=board('a');
  persistence.save(doc);
  await writing.promise;
  doc.cards.push({markdown:'关窗前的最后修改'}); persistence.save(doc);
  const closing = persistence.flush();
  first.resolve(); await closing;
  assert.equal(saved.at(-1).cards[0].markdown,'关窗前的最后修改');

  fail=true; doc.cards[0].markdown='保留在内存'; await persistence.save(doc);
  await assert.rejects(persistence.flush(),/磁盘已满/);
  assert.equal(persistence.draft('linear','a').cards[0].markdown,'保留在内存');
  fail=false; await persistence.flush();
  assert.equal(saved.at(-1).cards[0].markdown,'保留在内存');
});

test('asynchronous paste is committed to the original unit and included in close and subsequent reload', async () => {
  const image=Promise.withResolvers(), snapshots=new Map();
  const persistence=new BoardPersistence(async doc=>snapshots.set(doc.unitId,structuredClone(doc)),()=>{});
  const first=board('a'),other=board('b');
  const pasting=persistence.pasteImage(first,{x:11,y:12},()=>image.promise,()=>{});
  await persistence.save(other); await persistence.waitForUnit('linear','b');
  assert.equal(snapshots.get('b').cards.length,0);
  const reopen=persistence.waitForUnit('linear','a').then(()=>snapshots.get('a'));
  let closed=false;
  const closing=persistence.flush().then(()=>{closed=true;});
  await Promise.resolve(); assert.equal(closed,false);
  image.resolve('assets/test.png');
  await pasting;
  const restored=await reopen;
  assert.equal(restored.cards[0].imageAsset,'assets/test.png');
  assert.equal(restored.cards[0].x,11);
  await closing; assert.equal(closed,true);
});
