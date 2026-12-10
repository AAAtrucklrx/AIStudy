// Run after npm run build on a graphical desktop. Each resolution gets a fresh profile.
// Only the file chooser and the remote model's SSE replies are supplied by the fixture.
import assert from 'node:assert/strict';
import { copyFile, mkdir, mkdtemp, rename, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { _electron } from 'playwright-core';
import electron from 'electron';
import { replayModel, setupModel } from '../tests/e2e/chat.mjs';
import { writeLesson, sourceLine, question, answer } from '../tests/e2e/ux-lesson.mjs';

const desktop = resolve(import.meta.dirname, '..');
const artifacts = join(desktop, 'test-artifacts', 'ux-review');
const tmp = await mkdtemp(join(tmpdir(), 'aifs-ux-'));
const shots = [];
const right = b => b.x + b.width, bottom = b => b.y + b.height;
const center = b => ({x:b.x + b.width / 2, y:b.y + b.height / 2});
function near(actual, expected, tolerance, name) {
  assert.ok(Math.abs(actual - expected) < tolerance, name + '：' + actual + '，预期 ' + expected);
}
function inside(box, view, name) {
  assert.ok(box.x >= view.x - 1 && box.y >= view.y - 1 && right(box) <= right(view) + 1 && bottom(box) <= bottom(view) + 1,
    name + ' 越界 ' + JSON.stringify({box,view}));
}
async function settle(measure, ok, name) {
  let value;
  for (let i = 0; i < 100; i++) {
    value = await measure();
    if (ok(value)) return value;
    await delay(30);
  }
  assert.fail(name + '：' + JSON.stringify(value));
}
async function drag(page, start, dx, dy, button = 'left') {
  await page.mouse.move(start.x,start.y);
  await page.mouse.down({button});
  await page.mouse.move(start.x + dx,start.y + dy,{steps:8});
  await page.mouse.up({button});
}
async function preserveClipboard(app) {
  await app.evaluate(async ({clipboard, ClipboardItem}) => {
    globalThis.uxClipboard = [];
    for (const item of await clipboard.read()) {
      const entries = {};
      for (const type of item.types) entries[type] = await item.getType(type);
      if (item.types.length) globalThis.uxClipboard.push(new ClipboardItem(entries));
    }
  });
  return () => app.evaluate(async ({clipboard}) => {
    if (globalThis.uxClipboard.length) await clipboard.write(globalThis.uxClipboard);
    else clipboard.clear();
  });
}

async function inspect(size, lesson, capture) {
  const app = await _electron.launch({executablePath:electron, chromiumSandbox:true,
    args:['--force-device-scale-factor=1', '--user-data-dir=' + join(tmp, 'profile-' + size.width),desktop],
    env:{...process.env,AIFS_STARRY_BASE_URL:'http://127.0.0.1:1'}});
  let restoreClipboard;
  try {
    const page = await app.firstWindow(), errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.setDefaultTimeout(8000);
    await app.evaluate(({BrowserWindow}, {width,height}) => {
      const window = BrowserWindow.getAllWindows()[0];
      window.setContentSize(width,height); window.show(); window.focus();
    },size);
    // Some window managers include their border in setContentSize. Calibrate against the rendered client.
    await settle(() => page.evaluate(() => innerWidth), width => width === size.width, '窗口宽度');
    const actual = await page.evaluate(() => ({width:innerWidth,height:innerHeight}));
    if (actual.height !== size.height) {
      await app.evaluate(({BrowserWindow}, dy) => {
        const w = BrowserWindow.getAllWindows()[0], [width,height] = w.getSize();
        w.setSize(width, height + dy);
      },size.height - actual.height);
    }
    await page.waitForFunction(s => innerWidth === s.width && innerHeight === s.height,size);
    const view = {x:0,y:0,...size};
    async function shot(name) {
      if (!capture) return;
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
      const png = await page.screenshot({path:join(tmp,name)});
      assert.deepEqual([png.readUInt32BE(16),png.readUInt32BE(20)],[size.width,size.height]);
      shots.push(name);
    }
    restoreClipboard = await preserveClipboard(app);
    await app.evaluate(({dialog}, folder) => {
      dialog.showOpenDialog = async () => ({canceled:false,filePaths:[folder]});
    },lesson.folder);
    await page.locator('#import-dir').click();
    await page.locator('.book-card .read-action').click();
    const frame = page.locator('#reader-host');
    const book = page.frameLocator('#reader-host').frameLocator('#book');
    const paper = book.locator('html[data-reader-ready="ok"]');
    await paper.waitFor();
    await page.locator('#board-note:enabled').waitFor();
    await book.locator('#content img[src$="projection.png"]').evaluate(img => img.decode());
    await paper.evaluate(node => node.ownerDocument.fonts.ready.then(() => undefined));
    const bounds = () => frame.boundingBox();
    const canvas = page.locator('#board-viewport');
    const canvasBox = () => canvas.boundingBox();
    const rootHeight = await settle(() => paper.evaluate(node => ({
      client:node.clientHeight, scroll:node.scrollHeight, offset:node.ownerDocument.defaultView.scrollY
    })), v => v.client > size.height && v.client >= v.scroll - 4 && v.offset === 0,'纸张内部仍可滚动或内容没有撑开');
    const start = await bounds(), boardView = await canvasBox();
    near(start.height,rootHeight.scroll,5,'纸张与教材高度');
    assert.ok(start.width >= 720 && start.width <= 760);
    const free = (right(boardView) - right(start)) / size.width;
    assert.ok(free >= .35, '首屏右侧留白比例 ' + free);
    async function bookPoint(locator, point = 'center') {
      const rel = await locator.evaluate((el,anchor) => {
        const win = el.ownerDocument.defaultView, b = el.getBoundingClientRect();
        return {x:(b.x + b.width / 2) / win.innerWidth,y:(b.y + (anchor === 'top' ? 0 : b.height / 2)) / win.innerHeight};
      },point);
      const f = await bounds();
      return {x:f.x + rel.x * f.width,y:f.y + rel.y * f.height};
    }
    async function moveToBook(locator, click = false) {
      const p = await bookPoint(locator);
      await page.mouse.move(p.x,p.y);
      if (click) await page.mouse.click(p.x,p.y);
      return p;
    }
    async function wheelPaper(dy) {
      const f = await bounds();
      await page.mouse.move(Math.max(16,f.x + f.width / 2),boardView.y + Math.min(200,boardView.height / 2));
      await page.mouse.wheel(0,dy);
      await settle(bounds, next => Math.abs(next.y - f.y + dy) < 2,'正文滚轮平移');
    }
    await page.mouse.move(size.width - 100,boardView.y + 100);
    await shot('01-open-default.png');

    const source = book.locator('#content p').filter({hasText:sourceLine}).first();
    const destination = boardView.y + boardView.height * .41;
    await wheelPaper(Math.round((await bookPoint(source,'top')).y - destination));
    await moveToBook(source);
    const pin = book.locator('#desktop-block-tools').getByRole('button',{name:'贴到白板'});
    await pin.waitFor();
    await moveToBook(pin,true);
    const clip = page.locator('.board-card[data-kind=excerpt]').filter({hasText:sourceLine});
    await clip.waitFor();
    const initialSource = await bookPoint(source,'top'), initialCard = await clip.boundingBox();
    near(initialCard.y,initialSource.y,2,'摘录卡片与段落顶边');
    assert.ok(initialCard.x >= right(await bounds()));
    await wheelPaper(500);
    const scrolled = await bookPoint(source,'top'), cardAfter = await clip.boundingBox();
    near(initialSource.y - scrolled.y,500,2,'原文向上移动');
    const drift = Math.abs((scrolled.y - cardAfter.y) - (initialSource.y - initialCard.y));
    assert.ok(drift < 2, '卡片与正文不同步 ' + drift);
    await wheelPaper(-730);
    const beforeReturn = await bookPoint(source);
    await clip.getByRole('button',{name:'回到原文'}).click();
    await book.locator('p.reader-source-highlight').filter({hasText:sourceLine}).waitFor({state:'attached'});
    const located = await settle(() => bookPoint(source), point => Math.abs(point.y - beforeReturn.y) > 150,'原文回跳未移动到目标段落');
    assert.ok(located.y > boardView.y && located.y < bottom(boardView),'未定位回摘录的段落');
    const offset = (await bookPoint(source,'top')).y - destination;
    if (Math.abs(offset) >= 2) await wheelPaper(Math.round(offset));

    // Drag an actual text range. Find glyph centers in the textbook, then map through both frames.
    async function selectWords() {
      const local = await source.evaluate(el => {
        const text = el.firstChild, doc = el.ownerDocument, w = doc.defaultView;
        const glyph = index => {
          const range = doc.createRange();
          range.setStart(text,index); range.setEnd(text,index + 1);
          const r = range.getBoundingClientRect();
          return {x:(r.left + r.width * .1) / w.innerWidth,y:(r.top + r.height / 2) / w.innerHeight};
        };
        return [glyph(0),glyph(12)];
      });
      const f = await bounds();
      const [a,b] = local.map(p => ({x:f.x + f.width*p.x,y:f.y + f.height*p.y}));
      await page.mouse.move(a.x,a.y); await page.mouse.down();
      await page.mouse.move(b.x,b.y,{steps:6});
      await page.mouse.up();
      const bar = page.locator('#selection-tools');
      await bar.waitFor({timeout:240});
      const selected = await source.evaluate(el => {
        const doc = el.ownerDocument, s = doc.getSelection(), r = s.getRangeAt(0).getBoundingClientRect();
        return {text:s.toString(),top:r.top/doc.defaultView.innerHeight,bottom:r.bottom/doc.defaultView.innerHeight,
          left:r.left/doc.defaultView.innerWidth,right:r.right/doc.defaultView.innerWidth};
      });
      assert.ok(selected.text.length >= 8 && sourceLine.startsWith(selected.text));
      const tool = await bar.boundingBox(); inside(tool,view,'划词浮条');
      const top = f.y + f.height * selected.top, end = f.y + f.height * selected.bottom;
      const gap = tool.y >= end ? tool.y - end : top - bottom(tool);
      assert.ok(gap >= -1 && gap <= 24,'浮条叠字或偏离选区 ' + gap);
      assert.ok(right(tool) > f.x + selected.left*f.width && tool.x < f.x + selected.right*f.width);
      return gap;
    }
    await book.locator('.reader-source-highlight').first().waitFor({state:'detached'});
    const gap = await selectWords();
    await pin.waitFor();
    await shot('02-scroll-hover-excerpt.png');

    // Blank-board mouse drag and zoom at the pointer, then paste with the nested textbook focused.
    const blank = {x:right(boardView)-80,y:boardView.y+95};
    assert.ok(await page.evaluate(p => document.elementFromPoint(p.x,p.y)?.id === 'board-viewport',blank));
    const beforeDrag = await bounds();
    await drag(page,blank,-70,46);
    const afterDrag = await bounds();
    near(afterDrag.x-beforeDrag.x,-70,2,'空白拖动 X'); near(afterDrag.y-beforeDrag.y,46,2,'空白拖动 Y');
    const mouse = await moveToBook(source);
    const world = {x:(mouse.x-afterDrag.x)/afterDrag.width,y:(mouse.y-afterDrag.y)/afterDrag.height};
    await page.keyboard.down('Control');
    try { await page.mouse.wheel(0,178); } finally { await page.keyboard.up('Control'); }
    await settle(() => page.locator('#board-scale').textContent(), v => Math.abs(parseInt(v)-70) <= 1,'指针缩放到 70%');
    const smaller = await bounds();
    near(smaller.x + world.x*smaller.width,mouse.x,2,'缩放中心 X'); near(smaller.y + world.y*smaller.height,mouse.y,2,'缩放中心 Y');
    await selectWords();
    await moveToBook(source,true);
    const note = '复习时先画垂线，再用点积核对投影长度。';
    async function paste(card, prepare) {
      await moveToBook(source,true);
      assert.ok(await source.evaluate(el => el.ownerDocument.hasFocus()),'Ctrl+V 前正文未获得焦点');
      await prepare();
      const beforePaste = await bounds();
      await page.keyboard.press('Control+v');
      await card.waitFor();
      const b = await card.boundingBox();
      inside(b,await canvasBox(),'粘贴卡片');
      const afterPaste = await bounds();
      near(afterPaste.x,beforePaste.x,2,'可见区域充足时粘贴不应横移画布');
      near(afterPaste.y,beforePaste.y,2,'可见区域充足时粘贴不应纵移画布');
      assert.ok(b.x >= right(afterPaste)-1,'粘贴卡片覆盖正文');
    }
    const memo = page.locator('.board-card[data-kind=note]').filter({hasText:note});
    const image = page.locator('.board-card[data-kind=image]');
    await paste(memo, () => app.evaluate(({clipboard},str) => clipboard.writeText(str),note));
    await paste(image, () => app.evaluate(async ({clipboard,ClipboardItem},bytes) => {
      await clipboard.write([new ClipboardItem({'image/png':new Blob([Buffer.from(bytes,'base64')],{type:'image/png'})})]);
    },lesson.png.toString('base64')));
    await image.locator('img').evaluate(img => img.decode());
    // Arrange the new cards across the available canvas and connect them by their real handles.
    const imageHeading = center(await image.locator('h3').boundingBox());
    await drag(page,imageHeading,Math.min(280,right(boardView) - right(await image.boundingBox()) - 35),76);
    const from = center(await memo.locator('.board-link-handle').boundingBox());
    const to = center(await image.locator('.board-card-content').boundingBox());
    await drag(page,from,to.x-from.x,to.y-from.y);
    await page.locator('.board-edge:not(.preview)').waitFor({state:'attached'});
    await page.mouse.move(blank.x,blank.y);
    await book.locator('#desktop-block-tools').waitFor({state:'hidden'});
    for (const short of [clip,memo]) {
      const overflow = await short.locator('.board-card-content').evaluate(el => el.scrollHeight - el.clientHeight);
      assert.ok(overflow <= 1,'短卡片多出滚动条 ' + overflow + 'px');
    }
    await shot('03-zoom-pan-paste.png');

    await page.locator('#board-center').click();
    await page.locator('#pet').click();
    const panel = page.locator('#chat-panel'), original = await panel.boundingBox();
    await drag(page,center(await panel.locator('.chat-header h2').boundingBox()),-44,-100);
    const moved = await panel.boundingBox();
    near(moved.x-original.x,-44,2,'浮窗拖动 X'); near(moved.y-original.y,-100,2,'浮窗拖动 Y');
    await drag(page,center(await panel.locator('[data-edge=se]').boundingBox()),38,84);
    const expanded = await panel.boundingBox();
    near(expanded.width-moved.width,38,2,'浮窗宽度'); near(expanded.height-moved.height,84,2,'浮窗高度');
    inside(expanded,view,'悬浮窗');
    const replay = await replayModel({prompt:question,reply:answer});
    try {
      await setupModel(page,replay.baseURL);
      await page.locator('#question').fill(question);
      await page.locator('#question').press('Enter');
      await page.locator('.assistant .reply-actions').waitFor();
      replay.check();
    } finally { await replay.close(); }
    await page.locator('.assistant .katex').first().waitFor();
    await page.locator('.tool-trace').first().waitFor();
    await page.locator('.assistant pre code').waitFor();
    await shot('04-chat-floating.png');
    await page.locator('#expand-chat').click();
    await page.locator('#panel-divider').waitFor();
    const dock = await panel.boundingBox(), split = await canvasBox();
    inside(dock,view,'停靠侧栏');
    assert.ok(right(split) <= dock.x + 1 && right(split) >= dock.x - 20,'停靠侧栏没有与白板分栏');
    await page.locator('.assistant .reply-actions').getByRole('button',{name:'贴到白板'}).click();
    const ai = page.locator('.board-card[data-kind=ai]'); await ai.waitFor();
    inside(await ai.boundingBox(),await canvasBox(),'停靠时的回答卡片');
    const dockPaper = await bounds();
    assert.ok(dockPaper.x >= split.x - 1 && right(dockPaper) <= right(split) + 1,'贴回答后裁掉了纸张');
    await shot('05-chat-docked.png');
    await page.locator('#close-chat').click();
    await page.locator('#back-shelf').click();
    await page.locator('#shelf-settings').click();
    await page.locator('#settings-form select[name=provider]').selectOption('deepseek');
    assert.equal(await page.locator('#custom-model-fields').isVisible(),false);
    await shot('06-shelf-and-settings.png');
    assert.deepEqual(errors,[]);
    console.log('PASS %d×%d 右侧留白 %s%%，纸张 %dpx，同步滚动误差 %spx，划词间距 %spx；拖动、缩放、正文焦点图文粘贴、回跳、问答分栏及贴卡。',
      size.width,size.height,(free*100).toFixed(1),rootHeight.client,drift.toFixed(2),gap.toFixed(1));
  } finally {
    try { await restoreClipboard?.(); } finally { await app.close(); }
  }
}

try {
  const lesson = await writeLesson(tmp);
  await inspect({width:1366,height:820},lesson,true);
  await inspect({width:1920,height:1080},lesson,false);
  assert.equal(shots.length,6);
  await mkdir(artifacts,{recursive:true});
  // Publish only a complete, verified set. tmp and the workspace can be on different devices.
  for (const name of shots) {
    await copyFile(join(tmp,name),join(artifacts,name+'.tmp'));
    await rename(join(artifacts,name+'.tmp'),join(artifacts,name));
  }
  console.log('六张 Electron 实景截图已保存到 ' + artifacts);
} finally { await rm(tmp,{recursive:true,force:true}); }
