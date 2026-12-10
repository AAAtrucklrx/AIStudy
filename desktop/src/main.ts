import { app, BrowserWindow, clipboard, dialog, ipcMain, nativeImage, session, shell, type IpcMainInvokeEvent } from 'electron';
import { randomUUID } from 'node:crypto';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { importSlides, listSlides, pagePreview } from './slides.js';
import { checkRelease, listBookUpdates, updateInstalledBook, validatedReleaseURL } from './update.js';
import { loadSessions, saveSessions } from './sessions.js';
import { loadBoard, saveBoard, saveBoardImage, readBoardImage, exportBoards, importBoards } from './board.js';
import { submitFeedback } from './feedback.js';
import { companionIPC } from './companion-ipc.js';
import { finishRemovals, importBook, listBooks, removeBook, withLibraryWrite } from './library.js';
import { startReaderServer } from './server.js';

const ui = join(dirname(fileURLToPath(import.meta.url)), 'ui');
const home = pathToFileURL(join(ui, 'index.html')).href;
let win: BrowserWindow | undefined;
let service: Awaited<ReturnType<typeof startReaderServer>>;
let userData: string;

function handle(name: string, fn: (...args: any[]) => unknown) {
  ipcMain.handle(name, (event: IpcMainInvokeEvent, ...args) => {
    const frame = event.senderFrame;
    if (!win || event.sender !== win.webContents || frame !== win.webContents.mainFrame || frame.url !== home) {
      throw new Error('该页面无权操作桌面书架。');
    }
    return fn(...args);
  });
}

async function open() {
  userData = app.getPath('userData');
  try { await finishRemovals(userData); }
  catch (error) { dialog.showErrorBox('课件清理尚未完成', error instanceof Error ? error.message : String(error)); }
  service = await startReaderServer(userData, ui);
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, answer) => answer(false));
  win = new BrowserWindow({
    title: 'AIStudy · 伴学书架', width: 1320, height: 850, minWidth: 780, minHeight: 560,
    backgroundColor: '#f8f7f1', autoHideMenuBar: true,
    webPreferences: { preload: join(ui, 'preload.cjs'), sandbox: true, nodeIntegration: false, contextIsolation: true, webviewTag: false }
  });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-frame-navigate', (event) => {
    if (event.isMainFrame ? event.url !== home : new URL(event.url).origin !== service.origin) event.preventDefault();
  });
  const window = win;
  let rendererReady = false, mayClose = false, closeRequest = '';
  handle('workspace:watch-close', () => { rendererReady = true; });
  window.webContents.on('render-process-gone', () => { rendererReady = false; closeRequest = ''; });
  window.on('close', event => {
    if (!rendererReady || mayClose) return;
    event.preventDefault();
    if (closeRequest) return;
    closeRequest = randomUUID();
    window.webContents.send('workspace:prepare-close',closeRequest);
  });
  handle('workspace:finish-close', async (requestId, problem) => {
    if (!closeRequest || requestId !== closeRequest) throw Error('关闭请求已经结束。');
    if (problem !== null) {
      const choice = await dialog.showMessageBox(window, {
        type:'warning',title:'白板尚未保存',message:'保存失败，仍要退出阅读器吗？',
        detail:String(problem),buttons:['返回阅读器','放弃未保存的修改并退出'],defaultId:0,cancelId:0,
      });
      if (choice.response !== 1) { closeRequest = ''; return; }
    }
    // Also let main-process writes already submitted by the session controls finish.
    await withLibraryWrite(async () => {});
    mayClose = true;
    window.close();
  });
  handle('shelf:state', async () => ({ origin: service.origin, books: await listBooks(userData) }));
  handle('shelf:import', async (kind: string) => {
    if (kind !== 'directory' && kind !== 'zip') throw new Error('请选择交付目录或 ZIP 文件。');
    const selected = await dialog.showOpenDialog(win!, kind === 'directory'
      ? { title: '选择教材目录', properties: ['openDirectory'] }
      : { title: '选择教材 ZIP', properties: ['openFile'], filters: [{ name: '教材 ZIP', extensions: ['zip'] }] });
    if (selected.canceled) return null;
    return importBook(userData, selected.filePaths[0]);
  });
  handle('shelf:remove', bookId => removeBook(userData, bookId, async book => {
    const answer = await dialog.showMessageBox(win!, {
      type: 'warning', title: '移除教材', message: '移除《' + book.title + '》？',
      detail: '将从本机删除这本教材的所有版本、课件、预览缓存、白板笔记与图片，以及全部问答历史。需要保留白板时，请先取消并导出备份。',
      buttons: ['取消', '移除教材'], defaultId: 0, cancelId: 0
    });
    return answer.response === 1;
  }));
  handle('slides:list', bookId => listSlides(userData,bookId));
  handle('slides:page', (bookId,id,page) => pagePreview(userData,bookId,id,page));
  handle('slides:import', async bookId => {
    const chosen = await dialog.showOpenDialog(win!, { title: '选择老师的课件', properties: ['openFile'],
      filters: [{ name:'PDF 或 PowerPoint 课件',extensions:['pdf','pptx'] }] });
    return chosen.canceled ? null : importSlides(userData,bookId,chosen.filePaths[0]);
  });
  let release: Awaited<ReturnType<typeof checkRelease>> = null;
  handle('update:check', async () => {
    release = await checkRelease(app.getVersion());
    return release && { version: release.version, artifacts: [{platform: release.platform}] };
  });
  handle('update:open', platform => {
    if (!release || release.platform !== platform) throw new Error('当前平台没有可用的安装包。');
    return shell.openExternal(validatedReleaseURL(release.url));
  });
  handle('shelf:updates', () => listBookUpdates(userData));
  handle('shelf:update', id => updateInstalledBook(userData, id));
  handle('clipboard:write-text', text => {
    if (typeof text !== 'string') throw new Error('复制内容需要文本。');
    return clipboard.writeText(text);
  });
  handle('sessions:load', (book, unit) => loadSessions(userData, book, unit));
  handle('sessions:save', (book, unit, state) => saveSessions(userData, book, unit, state));
  handle('board:load', (book, unit) => loadBoard(userData, book, unit));
  handle('board:save', board => saveBoard(userData, board));
  handle('board:save-image', (book, input) => {
    // Normalize clipboard encodings to PNG before the workspace stores them.
    const maxBytes = 32 * 1024 * 1024;
    let image;
    if (typeof input === 'string' && input.length <= Math.ceil(maxBytes * 4 / 3) + 64 &&
        /^data:image\/(?:png|jpeg|webp);base64,/.test(input)) {
      image = nativeImage.createFromDataURL(input);
    } else if ((input instanceof Uint8Array || input instanceof ArrayBuffer) && input.byteLength <= maxBytes) {
      image = nativeImage.createFromBuffer(Buffer.from(new Uint8Array(input)));
    }
    if (!image || image.isEmpty()) throw new Error('无法读取剪贴板图片，请使用有效的图片文件。');
    return saveBoardImage(userData, book, image.toPNG());
  });
  handle('board:read-image', (book, path) => readBoardImage(userData, book, path));
  handle('board:export', async book => {
    const choice = await dialog.showSaveDialog(win!, {
      title: '导出整书白板', defaultPath: '教材白板.zip', filters: [{name:'白板备份', extensions:['zip']}]
    });
    if (choice.canceled || !choice.filePath) return false;
    await exportBoards(userData, book, choice.filePath);
    return true;
  });
  handle('board:import', async book => {
    const choice = await dialog.showOpenDialog(win!, {
      title: '导入备份并替换这本书的白板', properties:['openFile'], filters:[{name:'白板备份', extensions:['zip']}]
    });
    if (choice.canceled) return false;
    await importBoards(userData, book, choice.filePaths[0]);
    return true;
  });
  handle('feedback:submit', input => submitFeedback(input, app.getVersion()));
  companionIPC(handle,win,userData);
  await win.loadURL(home);
}
if (app.requestSingleInstanceLock()) {
  app.on('second-instance', () => { win?.restore(); win?.focus(); });
  app.whenReady().then(open).catch(error => { dialog.showErrorBox('伴学书架启动失败', error.message); app.quit(); });
  app.on('window-all-closed', () => app.quit());
  app.on('will-quit', () => { if (service) void service.close(); });
} else {
  app.quit();
}
