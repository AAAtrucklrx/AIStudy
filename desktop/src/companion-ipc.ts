import type { BrowserWindow } from 'electron';
import { randomUUID } from 'node:crypto';
import { answer, type Question, type ReaderCommand } from './agent.js';
import { testConnection } from './connection.js';
import { publicSettings, saveSettings, starryBase } from './settings.js';
import { listBooks } from './library.js';
import { bookNeedsUpdate } from './update.js';
import { downloadBook, getCatalog } from './catalog.js';

export function companionIPC(handle: (name:string,fn:(...args:any[])=>unknown)=>void, win:BrowserWindow, userData:string) {
  let active: AbortController | undefined;
  const pending = new Map<string,(error?:string)=>void>();
  handle('companion:settings', () => publicSettings(userData));
  handle('companion:test-connection', values => testConnection(userData, values));
  handle('companion:save', values => saveSettings(userData, values));
  handle('shelf:catalog', async () => {
    const [catalog, local] = await Promise.all([getCatalog(starryBase() + '/catalog.json'), listBooks(userData)]);
    const updates = local.filter(book => catalog.books.some(remote => remote.id === book.id && bookNeedsUpdate(book, remote)));
    return { ...catalog, updates: updates.map(book => book.id) };
  });
  handle('shelf:download', (bookId,entry) => downloadBook(userData,starryBase() + '/catalog.json',bookId,entry));
  handle('reader:result',(id,ok,error) => pending.get(id)?.(ok === true ? undefined : String(error || '定位失败，请重新打开教材。')));
  function control(command:ReaderCommand, signal:AbortSignal) {
    return new Promise<void>((resolve,reject) => {
      signal.throwIfAborted();
      const requestId = randomUUID();
      function done(error?:string) {
        pending.delete(requestId); clearTimeout(timer);
        signal.removeEventListener('abort',abort);
        if (error) reject(Error(error)); else resolve();
      }
      const abort = () => done('本次定位已取消。');
      const timer = setTimeout(() => done('教材定位超时。'),10000);
      pending.set(requestId,done);
      signal.addEventListener('abort',abort,{once:true});
      win.webContents.send('reader:control',{requestId,command});
    });
  }
  handle('companion:cancel',()=>active?.abort());
  handle('companion:chat',async(q:Question) => {
    if (active) throw Error('请等待当前回答完成或点击停止。');
    active = new AbortController();
    const signal = AbortSignal.any([active.signal,AbortSignal.timeout(180000)]);
    try {
      return await answer(userData,q,text=>win.webContents.send('companion:text',text), cmd=>control(cmd,signal),signal, name=>win.webContents.send('companion:tool',name));
    } catch (error) {
      if (signal.aborted) throw Error(active.signal.aborted ? '回答已停止。' : '模型连接超时，请检查网络后重试。');
      throw error;
    } finally { active = undefined; }
  });
  win.on('closed',()=>active?.abort());
}
