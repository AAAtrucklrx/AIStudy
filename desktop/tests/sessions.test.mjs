import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { loadSessions, saveSessions } from '../dist/sessions.js';
import { SessionHistory } from '../dist/ui/sessions.js';

const question = {role:'user',content:'为什么矩阵的秩保持不变？'};
const answer = {role:'assistant',content:'$r(A)$ [教材](aifs://unit/U1?block=b)'};
async function home(t) {
  const path = await mkdtemp(join(tmpdir(),'aifs-sessions-'));
  t.after(()=>rm(path,{recursive:true,force:true}));
  return path;
}

test('多会话及激活项按书节原子保存；坏快照不会覆盖历史，读取不需要凭据',async t=>{
  const dir=await home(t), a=await loadSessions(dir,'math','U1');
  const first=a.sessions[0];
  first.messages=[question,answer]; first.title='秩';
  a.sessions.push({id:'s-2',title:'行列式',updatedAt:2,messages:[]});
  a.activeId='s-2';
  await saveSessions(dir,'math','U1',a);
  assert.deepEqual(await loadSessions(dir,'math','U1'),a);
  assert.deepEqual((await loadSessions(dir,'math','U2')).sessions[0].messages,[]);
  assert.deepEqual((await loadSessions(dir,'other','U1')).sessions[0].messages,[]);
  for (const bad of [
    {...a,activeId:'unknown'}, {...a,sessions:[first,first]},
    {...a, sessions:[{...first,messages:[{role:'system',content:'oops'}]}]},
  ]) await assert.rejects(saveSessions(dir,'math','U1',bad));
  assert.deepEqual(await loadSessions(dir,'math','U1'),a);
  const file=join(dir,'workspaces/math/sessions/U1.json');
  const writes=Array.from({length:10},(_,n)=>saveSessions(dir,'math','U1',
    {...a,sessions:[first,{...a.sessions[1],title:String(n)}]}));
  for(let i=0;i<10;i++) assert.equal(JSON.parse(await readFile(file,'utf8')).activeId,'s-2');
  await Promise.all(writes);
  assert.equal((await loadSessions(dir,'math','U1')).sessions[1].title,'9');
  assert.deepEqual(await readdir(join(dir,'workspaces/math/sessions')),['U1.json']);
  await writeFile(file,'corrupt');
  await assert.rejects(loadSessions(dir,'math','U1'));
  await assert.rejects(saveSessions(dir,'math','U1',a));
  assert.equal(await readFile(file,'utf8'),'corrupt');
});

test('非法书节标识或链接不能跨目录读写会话',async t=>{
  const dir=await home(t), other=await home(t);
  const data=await loadSessions(dir,'math','U1');
  for (const id of ['../x','a/b','con','a\\b','nul.']) {
    await assert.rejects(loadSessions(dir,id,'U1'));
    await assert.rejects(saveSessions(dir,'math',id,data));
  }
  await symlink(other,join(dir,'workspaces','other'));
  await assert.rejects(saveSessions(dir,'other','U1',data));
  assert.deepEqual(await readdir(other),[]);
});

function apiFor(dir) {
  return {loadSessions:(b,u)=>loadSessions(dir,b,u),saveSessions:(b,u,s)=>saveSessions(dir,b,u,s)};
}

test('首问命名、新建、切换、手动命名、删除与重开保留有效激活项',async t=>{
  const dir=await home(t), errors=[];
  const history=new SessionHistory(apiFor(dir),()=>{},e=>errors.push(e));
  await history.bind('math','U1'); const first=history.state.activeId;
  await history.append([question,answer]);
  assert.equal(history.state.sessions[0].title,question.content);
  await history.create(); const second=history.state.activeId;
  assert.notEqual(first,second);
  await history.rename('我的题解'); await history.append([question]);
  assert.equal(history.state.sessions[1].title,'我的题解');
  await history.select(first); assert.deepEqual(history.messages(),[question,answer]);
  history.leave(); await history.bind('math','U1');
  assert.equal(history.state.activeId,first);
  await history.remove(); assert.equal(history.state.activeId,second);
  await history.remove(); assert.equal(history.state.sessions.length,1);
  assert.deepEqual(history.messages(),[]); assert.deepEqual(errors,[]);
});

test('切节丢弃旧加载回调，写入失败保留上一快照且不会串节',async t=>{
  const dir=await home(t), api=apiFor(dir), gate=Promise.withResolvers();
  const stale=await api.loadSessions('math','U1');
  const started=Promise.withResolvers(),errors=[];
  const history=new SessionHistory({...api,loadSessions:(b,u)=>{
    if (u !== 'U1') return api.loadSessions(b,u);
    started.resolve(); return gate.promise;
  }},()=>{},e=>errors.push(e));
  const old=history.bind('math','U1');
  await started.promise;
  await history.bind('math','U2'); const current=history.state.activeId;
  gate.resolve(stale); await old;
  assert.equal(history.state.activeId,current);
  await history.append([question]);
  assert.equal((await api.loadSessions('math','U1')).sessions[0].messages.length,0);
  assert.deepEqual((await api.loadSessions('math','U2')).sessions[0].messages,[question]);

  const failing=new SessionHistory({...api,saveSessions:async()=>{throw Error('磁盘已满');}},()=>{},e=>errors.push(e));
  await failing.bind('math','U2');
  await assert.rejects(failing.append([answer]),/磁盘已满/);
  assert.deepEqual(failing.messages(),[question]);
});

test('迅速离开再返回同一节，等已发出的保存完成后读取历史',async t=>{
  const dir=await home(t), api=apiFor(dir), gate=Promise.withResolvers();
  const history = new SessionHistory({...api, saveSessions:async(...args)=>{await gate.promise;await api.saveSessions(...args);}},()=>{},()=>{});
  await history.bind('math','U1');
  const saving=history.append([question,answer]);
  history.leave();
  const reloading=history.bind('math','U1');
  gate.resolve();
  await Promise.all([saving,reloading]);
  assert.deepEqual(history.messages(),[question,answer]);
});

test('读取暂时失败后再次绑定同一节可恢复历史',async t=>{
  const dir=await home(t),api=apiFor(dir),errors=[];
  const expected=await api.loadSessions('math','U1');
  expected.sessions[0].messages=[question,answer]; await api.saveSessions('math','U1',expected);
  let attempts=0;
  const history=new SessionHistory({...api,loadSessions:(...args)=>{
    if (++attempts===1) throw Error('暂时无法读取');
    return api.loadSessions(...args);
  }},()=>{},e=>errors.push(e));
  await history.bind('math','U1');
  assert.equal(history.ready(),false);
  assert.match(errors[0],/暂时无法读取/);
  await history.bind('math','U1');
  assert.equal(history.ready(),true);
  assert.deepEqual(history.messages(),[question,answer]);
});
