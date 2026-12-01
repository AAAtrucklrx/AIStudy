import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve, join } from 'node:path';
import { _electron } from 'playwright-core';
import electron from 'electron';

const source = process.argv[2];
if (!source) throw Error('请传入一个真实的教材导出目录。');
const packaged = process.env.AIFS_DESKTOP_EXECUTABLE;
const profile = await mkdtemp(join(tmpdir(), 'aifs-reader-check-'));
let app;
async function launch() {
  const args = ['--user-data-dir=' + profile];
  if (!packaged) args.push(resolve(import.meta.dirname, '..'));
  app = await _electron.launch({
    executablePath: packaged || electron, args, timeout: 30000,
    ...(process.env.AIFS_TEST_NO_SANDBOX === '1' ? { chromiumSandbox: false } : { chromiumSandbox: true })
  });
  const page = await app.firstWindow();
  page.setDefaultTimeout(20000);
  return page;
}
async function openBook(page) {
  await page.locator('.read-action').first().click();
  const section = page.frameLocator('#reader-host').frameLocator('#book');
  await section.locator('html[data-reader-ready="ok"]').waitFor();
  return page.frames().find(frame => frame.url().includes('/library/'));
}
try {
  let page = await launch();
  await app.evaluate(({ dialog }, source) => {
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [source] });
  }, resolve(source));
  await page.locator('#import-dir').click();
  let frame = await openBook(page);
  const snapshot = await frame.evaluate(async () => {
    await window.DSHNotes.ready;
    const notes = window.DSHNotes, content = await notes.exportNotes();
    const unit = document.documentElement.dataset.readerUnit;
    const note = {id:'desktop-restart-check', kind:'note', book:notes.book, bookKey:'local/' + notes.book,
      scope:['local',notes.book,notes.version,unit].join('/'), user:'local', version:notes.version, unit, created:Date.now(), text:'跨重启笔记'};
    await notes.importNotes({...content,items:[note]});
    const video = document.querySelector('video');
    if (video) {
      await new Promise((done, fail) => {
        const timer = setTimeout(() => fail(Error('视频未能拖动')), 10000);
        video.addEventListener('seeked', () => { clearTimeout(timer); done(); }, {once:true});
        function seek() { video.currentTime = Math.min(video.duration / 2, 1); }
        if (video.readyState >= 1) seek();
        else { video.addEventListener('loadedmetadata', seek, {once:true}); video.load(); }
      });
    }
    return {origin:location.origin, book:notes.book, version:notes.version, unit,
      formulas:document.querySelectorAll('.katex').length, videoSeek:video?.currentTime, notes:await notes.count(),
      position:JSON.parse(localStorage.getItem('aifs:last:'+notes.book) || 'null')};
  });
  assert.equal(snapshot.origin, 'http://127.0.0.1:47891');
  assert.ok(snapshot.notes && snapshot.position);
  assert.ok(snapshot.formulas > 0 && snapshot.videoSeek > 0, '请使用带公式与视频的真实验收教材');
  const resumeUnit = await frame.evaluate(() => {
    const next = Object.keys(window.__DATA__.units).find(id => id !== document.documentElement.dataset.readerUnit);
    if (!next) throw Error('位置恢复验收需至少两个单元。');
    location.hash = '#/' + next;
    return next;
  });
  await frame.waitForFunction(unit => JSON.parse(localStorage.getItem('aifs:last:' + window.DSHNotes.book)).unit === unit, resumeUnit);
  await app.close();
  page = await launch();
  frame = await openBook(page);
  await frame.waitForFunction(unit => document.documentElement.dataset.readerUnit === unit, resumeUnit);
  const restored = await frame.evaluate(async () => ({origin:location.origin,notes:(await window.DSHNotes.exportNotes()).items.map(n=>n.id)}));
  assert.equal(restored.origin, snapshot.origin);
  assert.ok(restored.notes.includes('desktop-restart-check'));
  console.log(JSON.stringify({ ...snapshot, restart:true, resumeUnit }));
} finally {
  await app?.close();
  await rm(profile,{recursive:true,force:true});
}
