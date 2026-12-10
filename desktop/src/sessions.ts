import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { withLibraryWrite } from './library.js';
import { atomicWrite, regularFile, workspaceDir, workspaceId } from './workspace.js';

interface SessionState {
  activeId: string;
  sessions: {id:string; title:string; updatedAt:number; messages:{role:'user'|'assistant'; content:string}[]}[];
}

function check(state: SessionState): SessionState {
  if (!Array.isArray(state?.sessions)) throw Error('会话历史格式无效。');
  const ids = new Set<string>();
  for (const item of state.sessions) {
    if (!item || typeof item.title !== 'string' || !item.title.trim() || !Number.isFinite(item.updatedAt)
        || !Array.isArray(item.messages) || !item.messages.every(m => m && ['assistant','user'].includes(m.role)
          && typeof m.content === 'string' && m.content.trim())) throw Error('会话记录不完整。');
    const id = workspaceId(item.id);
    if (ids.has(id)) throw Error('会话标识重复。');
    ids.add(id);
  }
  if (!ids.has(state.activeId)) throw Error('没有对应的当前会话。');
  return {activeId:state.activeId,sessions:state.sessions};
}

async function read(file:string, bookId:string, unitId:string) {
  if (!await regularFile(file)) return undefined;
  const data = JSON.parse(await readFile(file,'utf8'));
  if (data?.schemaVersion !== 1 || data.bookId !== bookId || data.unitId !== unitId) throw Error('会话文件与当前书节不匹配。');
  return check(data);
}

async function sessionFile(home:string, bookId:string, unitId:string) {
  const name = workspaceId(unitId) + '.json';
  return join(await workspaceDir(home,bookId,'sessions'),name);
}

export function loadSessions(home:string, bookId:string, unitId:string) {
  return withLibraryWrite(async () => {
    const previous = await read(await sessionFile(home,bookId,unitId), bookId, unitId);
    if (previous) return previous;
    const id = 's-' + randomUUID();
    return {activeId:id,sessions:[{id,title:'新对话',updatedAt:Date.now(),messages:[]}]};
  });
}

export function saveSessions(home:string, bookId:string, unitId:string, state:SessionState) {
  return withLibraryWrite(async () => {
    const validated = check(state);
    const file = await sessionFile(home,bookId,unitId);
    await read(file,bookId,unitId);
    await atomicWrite(file,JSON.stringify({schemaVersion:1,bookId,unitId,...validated}) + '\n');
  });
}
