import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const bookId = 'math', firstUnit = 'CH01-S01', secondUnit = 'CH01-S02';
const example = '取平面向量的两个分量，它的长度平方为 $x^2+y^2$。';
const note = '## 长度笔记\n\n长度平方为 $r^2$。';
const pasted = '从剪贴板粘贴的文字';
const book = page => page.frameLocator('#reader-host').frameLocator('#book');

async function selectRange(page, formulaOnly) {
  const body = book(page);
  await body.locator('html[data-reader-ready="ok"]').waitFor();
  await body.locator('#content').evaluate(node => node.ownerDocument.getSelection().removeAllRanges());
  await page.locator('#selection-tools').waitFor({state:'hidden'});
  const math = body.locator('#content [data-reader-block] .katex').first();
  await math.scrollIntoViewIfNeeded();
  const selection = await math.evaluate((math, pure) => {
    const doc = math.ownerDocument, target = pure ? math : math.closest('p');
    if (!target) throw Error('试读正文中的公式缺少所在段落');
    target.scrollIntoView({block:'center'});
    const range = doc.createRange();
    range.selectNodeContents(target);
    const selected = doc.getSelection();
    selected.removeAllRanges(); selected.addRange(range);
    return {unitId:doc.documentElement.dataset.readerUnit, blockId:math.closest('[data-reader-block]').dataset.readerBlock,
      latex:math.querySelector('annotation').textContent};
  },formulaOnly);
  await page.locator('#selection-tools').waitFor();
  assert.equal(selection.latex,'x^2+y^2');
  return { ...selection, text:formulaOnly ? selection.latex : example };
}

export const selectPassage = page => selectRange(page, false);

async function blankPoint(page) {
  return page.locator('#board-viewport').evaluate(view => {
    const box = view.getBoundingClientRect();
    for (let y = box.top + 30; y < box.bottom - 15; y += 40) {
      for (let x = box.left + 8; x < box.right - 8; x += 40) {
        if (view.ownerDocument.elementFromPoint(x,y) === view) return {x,y};
      }
    }
    throw Error('白板视口中没有可点击的空白位置');
  });
}

async function copySelection(app,page,expected) {
  await page.locator('#copy-selection').click();
  for (let i=0; i<50; i++) {
    if (await app.evaluate(async ({clipboard},text) => await clipboard.readText() === text, expected)) return;
    await delay(60);
  }
  assert.fail('系统剪贴板与选区文本不一致');
}

async function switchUnit(page, unit) {
  const body = book(page), toggle = body.locator('#reader-toc-toggle');
  // The nested iframe is scaled by the whiteboard. Convert the reader's local
  // click point to the real window coordinates before sending a mouse event.
  async function clickInBook(locator) {
    await locator.scrollIntoViewIfNeeded();
    const point = await locator.evaluate(node => {
      const box = node.getBoundingClientRect(), win = node.ownerDocument.defaultView;
      const x = box.left + box.width / 2, y = box.top + box.height / 2;
      if (!node.contains(node.ownerDocument.elementFromPoint(x,y))) throw Error('教材导航被其他元素遮挡。');
      return { x:x / win.innerWidth, y:y / win.innerHeight };
    });
    const frame = await page.locator('#reader-host').boundingBox();
    await page.mouse.click(frame.x + frame.width * point.x, frame.y + frame.height * point.y);
  }
  if (await toggle.isVisible() && await toggle.getAttribute('aria-expanded') !== 'true') await clickInBook(toggle);
  await clickInBook(body.locator('#sidebar a[data-unit="'+unit+'"]'));
  await body.locator('html[data-reader-unit="'+unit+'"]').waitFor();
}

export async function assertBoardRestored(page, snapshot) {
  await book(page).locator('html[data-reader-unit="'+snapshot.unitId+'"]').waitFor();
  for (const card of snapshot.cards) {
    await page.locator('.board-card[data-card-id="'+card.id+'"]').waitFor({state:'attached'});
  }
  const actual = await page.evaluate(([book,unit]) => window.desktop.loadBoard(book,unit),[bookId,snapshot.unitId]);
  for (const card of snapshot.cards) assert.deepEqual(actual.cards.find(row => row.id === card.id),card);
  for (const edge of snapshot.edges) assert.deepEqual(actual.edges.find(row => row.id === edge.id),edge);
  const png = await page.evaluate(([book,asset]) => window.desktop.readBoardImage(book,asset),[bookId,snapshot.asset]);
  assert.equal(png,snapshot.png);
  await page.waitForFunction(() => document.querySelector('.board-card[data-kind=image] img')?.naturalWidth === 2);
}

export async function exerciseBoard(app, page) {
  await page.locator('#board-note:enabled').waitFor();
  await page.locator('#board-center').click();
  const frame = page.locator('#reader-host');
  const original = await frame.boundingBox();
  await page.mouse.move(original.x+original.width/2, original.y+original.height/2);
  await page.keyboard.down('Control');
  try { await page.mouse.wheel(0,-100); } finally { await page.keyboard.up('Control'); }
  await page.waitForFunction(() => parseInt(document.querySelector('#board-scale').textContent,10) > 100);
  await page.locator('#board-center').click();
  const start = await blankPoint(page);
  await page.mouse.move(start.x,start.y); await page.mouse.down();
  await page.mouse.move(start.x+34,start.y+20,{steps:4}); await page.mouse.up();
  const moved = await frame.boundingBox();
  assert.ok(Math.abs(moved.x-original.x-34) < 1 && Math.abs(moved.y-original.y-20) < 1);
  await page.locator('#board-center').click();

  const formula = await selectRange(page,true);
  await copySelection(app,page,formula.latex);
  const selected = await selectPassage(page);
  await copySelection(app,page,selected.text);
  await page.locator('#copy-unit').click();
  let copiedUnit = false;
  for (let i=0; i<50 && !copiedUnit; i++) {
    copiedUnit = await app.evaluate(async ({clipboard},text) => {
      const result = await clipboard.readText();
      return result.includes(text) && result.includes('本节对应试读版次 $v1$。');
    },selected.text);
    if (!copiedUnit) await delay(60);
  }
  assert.ok(copiedUnit,'整节复制需包含原文、公式源码与后续段落');
  await selectPassage(page);
  await page.locator('#excerpt-selection').click();
  const excerpt = page.locator('.board-card[data-kind=excerpt]');
  await excerpt.locator('.katex').waitFor({state:'attached'});
  await excerpt.getByRole('button',{name:'回到原文'}).click();
  await book(page).locator('[data-reader-block="'+selected.blockId+'"].reader-source-highlight').waitFor();

  await page.locator('#board-note').click();
  await page.locator('.board-editor').fill(note);
  await page.locator('.board-editor').press('Control+Enter');
  const written = page.locator('.board-card[data-kind=note]').filter({has:page.getByRole('heading',{name:'长度笔记'})});
  await written.locator('.katex').waitFor({state:'attached'});
  await excerpt.locator('.board-link-handle').dragTo(written.locator('.board-card-content'));
  await page.locator('.board-edge:not(.preview)').waitFor({state:'attached'});

  let point = await blankPoint(page);
  await page.mouse.click(point.x,point.y);
  await app.evaluate(({clipboard},text) => clipboard.writeText(text),pasted);
  await page.keyboard.press('Control+v');
  await page.locator('.board-card[data-kind=note]').getByText(pasted,{exact:true}).waitFor();
  point = await blankPoint(page);
  await page.mouse.click(point.x,point.y);
  await app.evaluate(async ({clipboard,ClipboardItem,nativeImage}) => {
    const image = nativeImage.createFromBitmap(Buffer.from([0,0,255,255,0,255,0,255]),{width:2,height:1});
    const png = new Blob([image.toPNG()],{type:'image/png'});
    await clipboard.write([new ClipboardItem({'image/png':png})]);
  });
  await page.keyboard.press('Control+v');
  await page.waitForFunction(() => document.querySelector('.board-card[data-kind=image] img')?.naturalWidth === 2);

  // Leave the textbook visible at a non-default zoom while navigating with its own TOC.
  await page.locator('#board-center').click();
  await page.locator('#board-zoom-out').click();
  await page.waitForFunction(async ([book,unit]) => {
    const board = await window.desktop.loadBoard(book,unit);
    return board.cards.length === 4 && board.edges.length === 1 && board.viewport.scale < 1;
  },[bookId,selected.unitId]);
  const saved = await page.evaluate(([book,unit]) => window.desktop.loadBoard(book,unit),[bookId,selected.unitId]);
  const excerptCard = saved.cards.find(card => card.kind === 'excerpt');
  assert.deepEqual(excerptCard.source,{entry:'CH01',unitId:selected.unitId,blockId:selected.blockId,quote:selected.text});
  const writtenCard = saved.cards.find(card => card.markdown === note);
  assert.ok(writtenCard && saved.edges.some(edge => edge.from === excerptCard.id && edge.to === writtenCard.id));
  const asset = saved.cards.find(card => card.kind === 'image').imageAsset;
  const png = await page.evaluate(([book,ref]) => window.desktop.readBoardImage(book,ref),[bookId,asset]);
  assert.match(png,/^data:image\/png;base64,/);
  const snapshot = {unitId:selected.unitId,cards:saved.cards,edges:saved.edges,viewport:saved.viewport,asset,png};
  assert.equal(snapshot.unitId,firstUnit);
  await switchUnit(page,secondUnit);
  await page.waitForFunction(() => !document.querySelector('#board-note').disabled && !document.querySelector('.board-card'));
  await switchUnit(page,firstUnit);
  await assertBoardRestored(page,snapshot);
  assert.equal(await page.locator('#board-scale').innerText(), Math.round(saved.viewport.scale*100)+'%');
  return snapshot;
}
