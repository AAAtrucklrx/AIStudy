// Run after npm run build. Requires the Starry test venv and a desktop display.
// Use a private display for native clipboard checks. CHROME_BIN selects the admin browser.
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdtemp, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { _electron, chromium } from 'playwright-core';
import electron from 'electron';
import { startStarry } from '../tests/e2e/starry.mjs';
import { exerciseBoard, assertBoardRestored, selectPassage } from '../tests/e2e/board.mjs';
import { exerciseChat, assertChatRestored } from '../tests/e2e/chat.mjs';

const desktop = resolve(import.meta.dirname,'..');
const tmp = await mkdtemp(join(tmpdir(),'aifs-circle-'));
const profile = join(tmp,'profile');
let app, page, starry, adminBrowser;
const pageErrors = [];
async function launch() {
  const args = ['--user-data-dir=' + profile];
  if (process.env.AIFS_TEST_X11 === '1') args.push('--ozone-platform=x11');
  if (!process.env.AIFS_DESKTOP_EXECUTABLE) args.push(desktop);
  app = await _electron.launch({executablePath: process.env.AIFS_DESKTOP_EXECUTABLE || electron, args,
    env:{...process.env,AIFS_STARRY_BASE_URL:starry.base}, chromiumSandbox:true});
  page = await app.firstWindow();
  page.setDefaultTimeout(12000);
  page.on('pageerror', error => pageErrors.push(error.message));
  const prefs = await app.evaluate(({BrowserWindow}) => {
    const {sandbox,contextIsolation,nodeIntegration} = BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
    return {sandbox,contextIsolation,nodeIntegration};
  });
  assert.deepEqual(prefs,{sandbox:true,contextIsolation:true,nodeIntegration:false});
}
async function openBook() {
  await page.locator('.book-card[data-book-id=math] .read-action').click();
  await page.locator('#board-note:enabled').waitFor();
}
async function roundTripBoard(snapshot) {
  const archive = join(tmp,'白板备份.zip');
  await app.evaluate(({dialog},file) => {
    dialog.showSaveDialog = async () => ({canceled:false,filePath:file});
    dialog.showOpenDialog = async () => ({canceled:false,filePaths:[file]});
  },archive);
  const menu = page.locator('#board-backup summary');
  await menu.click(); await page.locator('#board-export').click();
  await page.getByText('白板备份已导出。',{exact:true}).waitFor();
  assert.ok((await stat(archive)).size > 0);
  await page.locator('#board-note').click();
  await page.locator('.board-editor').fill('仅用于检验备份还原');
  await page.locator('.board-editor').press('Control+Enter');
  const scratch = page.locator('.board-card').filter({hasText:'仅用于检验备份还原'});
  await scratch.waitFor();
  page.once('dialog', async prompt => {
    assert.match(prompt.message(), /替换/);
    await prompt.accept();
  });
  await menu.click(); await page.locator('#board-import').click();
  await scratch.waitFor({state:'detached'});
  await assertBoardRestored(page,snapshot);
}
async function resolveFeedback(passage) {
  await page.locator('#report-selection').click();
  const note = '请复核长度平方公式的说明。';
  await page.locator('#feedback-note').fill(note);
  await page.locator('#feedback-form [type=submit]').click();
  await page.locator('#feedback-dialog').waitFor({state:'hidden'});
  const headers = {Authorization:'Bearer ' + starry.token};
  const list = async status => {
    const res = await fetch(starry.base + '/api/admin/feedback?status=' + status,{headers});
    assert.equal(res.status,200);
    return (await res.json()).feedback;
  };
  const [row] = await list('open');
  assert.ok(row);
  for (const [key,value] of Object.entries({book_id:'math',version:'v1',entry:'CH01',unit_id:passage.unitId,
    block_id:passage.blockId,selected_text:passage.text,note,client_version:await app.evaluate(({app})=>app.getVersion())})) {
    assert.equal(row[key],value,key);
  }
  const bundledChrome = resolve(desktop,'../.devtools/chrome/chrome/chrome-linux64/chrome');
  const executablePath = process.env.CHROME_BIN || (existsSync(bundledChrome) ? bundledChrome : chromium.executablePath());
  adminBrowser = await chromium.launch({executablePath, chromiumSandbox:true});
  const admin = await adminBrowser.newPage();
  await admin.goto(starry.base + '/admin');
  await admin.locator('#token-input').fill(starry.token);
  await admin.locator('#connect-btn').click();
  const item = admin.locator('#feedback-list article').filter({hasText:note});
  await item.locator('summary').click();
  assert.ok((await item.innerText()).includes(passage.blockId));
  await item.getByRole('button',{name:'标记已处理'}).click();
  await item.waitFor({state:'detached'});
  await admin.locator('#feedback-filter').selectOption('resolved');
  await item.getByRole('button',{name:'重新打开'}).waitFor();
  const resolved = await list('resolved');
  assert.equal(resolved.length,1);
  assert.equal(resolved[0].id,row.id);
  assert.ok(resolved[0].resolved_at);
  assert.deepEqual(await list('open'),[]);
  await adminBrowser.close(); adminBrowser = undefined;
}

try {
  starry = await startStarry(tmp);
  await launch();
  await page.locator('#release-banner').waitFor();
  assert.match(await page.locator('#release-message').innerText(), /9\.8\.7/);
  // Capture the OS handoff. The published installer in this test is a placeholder.
  await app.evaluate(({shell}) => { shell.openExternal = async url => { globalThis.circleDownload = url; }; });
  await page.locator('#release-downloads button').click();
  const expected = process.platform === 'win32' ? 'Reader.exe' : process.env.APPIMAGE ? 'Reader.AppImage' : 'Reader.deb';
  assert.equal(await app.evaluate(()=>globalThis.circleDownload),starry.base + '/releases/9.8.7/' + expected);
  await page.locator('#dismiss-release').click();
  await page.locator('#release-banner').waitFor({state:'hidden'});
  console.log('PASS 客户端启动检查、安装包系统交接和关闭提示');
  await page.locator('#show-catalog').click();
  await page.locator('#catalog-items').getByRole('button',{name:'向量',exact:true}).click();
  await page.getByText('已加入书架。',{exact:true}).waitFor();
  await page.locator('#catalog-dialog [data-dismiss]').click();
  await openBook();
  let board, chat;
  await app.evaluate(async ({clipboard, ClipboardItem}) => {
    const previous = [];
    for (const item of await clipboard.read()) {
      const entries = {};
      for (const type of item.types) entries[type] = await item.getType(type);
      if (item.types.length) previous.push(new ClipboardItem(entries));
    }
    globalThis.previousClipboard = previous;
  });
  try {
    board = await exerciseBoard(app,page);
    await roundTripBoard(board);
    console.log('PASS 书源下载、正文复制摘录、画布操作、贴图连线、切节恢复和 ZIP 往返');
    chat = await exerciseChat(app,page);
    console.log('PASS 本地 HTTP 模型、浮窗、停靠、会话切换和回答贴板');
  } finally {
    await app.evaluate(async ({clipboard}) => {
      if (globalThis.previousClipboard.length) await clipboard.write(globalThis.previousClipboard);
      else clipboard.clear();
      delete globalThis.previousClipboard;
    });
  }
  await page.locator('#board-center').click();
  await resolveFeedback(await selectPassage(page));
  console.log('PASS 从选区提交反馈、管理页处理并经 API 核对');
  await page.locator('#back-shelf').click();
  await starry.update();
  await page.locator('#show-catalog').click();
  await page.locator('#catalog-items').getByRole('button',{name:'方程',exact:true}).waitFor();
  await page.locator('#catalog-dialog [data-dismiss]').click();
  const card = page.locator('.book-card[data-book-id=math]');
  await card.locator('.book-update-badge').waitFor();
  await card.locator('.update-book').click();
  await page.waitForFunction(()=>document.querySelector('.book-card select')?.value === 'v2');
  await card.locator('.book-update-badge').waitFor({state:'hidden'});
  const local = (await page.evaluate(()=>window.desktop.state())).books[0];
  assert.deepEqual(local.versions.find(v=>v.id==='v2').entries.map(e=>e.key).sort(),['CH01','CH02']);
  await openBook();
  await assertBoardRestored(page,board);
  console.log('PASS 新版本角标、一键更新、两个章节及原白板继承');
  await app.close(); app = undefined;
  await starry.close();
  await rm(join(profile,'companion-settings.json'));
  await launch(); await openBook();
  assert.equal((await page.evaluate(()=>window.desktop.settings())).hasKey,false);
  await assertBoardRestored(page,board);
  await assertChatRestored(page,chat);
  await page.locator('#back-shelf').click();
  await app.evaluate(({dialog}) => {
    dialog.showMessageBox = async (_window, options) => {
      globalThis.removalDetails = options.detail;
      return {response:options.cancelId};
    };
  });
  await page.locator('.remove-book').click();
  await page.locator('.remove-book:enabled').waitFor();
  const warning = await app.evaluate(() => globalThis.removalDetails);
  for (const asset of ['白板','图片','问答历史']) assert.ok(warning.includes(asset));
  assert.equal((await page.evaluate(()=>window.desktop.state())).books.length,1);
  assert.deepEqual(pageErrors,[]);
  console.log('PASS 断开 Starry、无模型密钥重启后恢复白板、图片、引用及会话');
} finally {
  try { await adminBrowser?.close(); } finally {
    try { await app?.close(); } finally {
      try { await starry?.close(); } finally { await rm(tmp,{recursive:true,force:true}); }
    }
  }
}
