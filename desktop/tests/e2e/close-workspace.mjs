// Run after the desktop build with a display and the Starry test venv.
import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readFile, rename, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { _electron } from 'playwright-core';
import electron from 'electron';
import { importBook } from '../../dist/library.js';
import { startStarry } from './starry.mjs';

const temp = await mkdtemp(join(tmpdir(),'aifs-close-check-'));
const profile = join(temp,'profile');
const file = join(profile,'workspaces/math/boards/CH01-S01.json');
let starry, app;
try {
  starry = await startStarry(temp);
  await mkdir(profile);
  await importBook(profile,join(temp,'packages/v1/CH01'),{version:'v1'});
  const args = ['--user-data-dir='+profile,resolve(import.meta.dirname,'../..')];
  app = await _electron.launch({executablePath:electron,chromiumSandbox:true,args,
    env:{...process.env,AIFS_STARRY_BASE_URL:starry.base}});
  const page = await app.firstWindow();
  page.setDefaultTimeout(12000);
  await page.locator('.read-action').first().click();
  await page.locator('#board-note').click();
  const editor = page.locator('.board-editor');
  await editor.fill('前一份内容');
  let stored = '';
  for (let i=0;i<120 && !stored.includes('前一份内容');i++) {
    stored = await readFile(file,'utf8').catch(()=> '');
    if (!stored.includes('前一份内容')) await delay(50);
  }
  assert.ok(stored.includes('前一份内容'));

  // Make exactly this temporary board unwritable on both Windows and Linux.
  await rename(file,file+'.previous');
  await mkdir(file);
  const finalText = '关窗时尚未落盘的修改';
  await editor.fill(finalText);
  await page.locator('#board-retry').waitFor();
  await app.evaluate(({BrowserWindow,dialog})=>{
    globalThis.closeWarning = null;
    dialog.showMessageBox = async (_window,options)=>{
      globalThis.closeWarning = options;
      return {response:0,checkboxChecked:false};
    };
    BrowserWindow.getAllWindows()[0].close();
  });
  for (let i=0;i<120 && !await app.evaluate(()=>Boolean(globalThis.closeWarning));i++) await delay(50);
  const warning = await app.evaluate(()=>globalThis.closeWarning);
  assert.match(warning.message,/保存失败/);
  assert.equal(warning.defaultId,0);
  await page.waitForFunction(()=>!document.body.inert);
  assert.ok((await page.locator('#board-cards').innerText()).includes(finalText) || await editor.count() > 0);

  await rm(file,{recursive:true}); await rename(file+'.previous',file);
  await app.close(); app=undefined;
  assert.equal(JSON.parse(await readFile(file,'utf8')).cards[0].markdown,finalText);
  console.log('PASS 关闭时写入失败可返回，恢复目标后退出会写入最后一次修改');
} finally {
  // This test's profile is disposable even if its assertion or UI driver fails.
  if (app) await app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows().forEach(w=>w.destroy())).catch(()=>{});
  await starry?.close();
  await rm(temp,{recursive:true,force:true});
}
