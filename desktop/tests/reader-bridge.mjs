// Run from a repository checkout with the root UI test dependencies installed.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { JSDOM } from 'jsdom';

const actions = await readFile(new URL('../dist/ui/reader-actions.js', import.meta.url), 'utf8');
const script = await readFile(new URL('../dist/ui/reader.js', import.meta.url), 'utf8');
const entry = '/library/demo/v1/CH01/index.html';
function readerPage(t) {
  const dom = new JSDOM('<iframe id="book"></iframe>', {
    url: 'http://127.0.0.1/reader.html?entry='+encodeURIComponent(entry), runScripts:'outside-only', pretendToBeVisual:true
  });
  t.after(() => dom.window.close());
  const win = dom.window;
  const messages = [];
  win.postMessage = message => messages.push(message);
  win.ResizeObserver = class { observe() {} disconnect() {} };
  win.IntersectionObserver = class { observe() {} disconnect() {} };
  win.eval(actions + "\n" + script);
  const frame = win.document.querySelector('iframe');
  const doc = frame.contentDocument;
  doc.open();
  doc.write('<main id="content"><article data-reader-block="b1"><p>前文<span class="katex"><annotation encoding="application/x-tex">x^2</annotation><span class="katex-html">x²</span></span>后文</p></article><article data-reader-block="b2">下一段</article></main>');
  doc.close();
  doc.documentElement.dataset.readerUnit = 'u1';
  frame.dispatchEvent(new win.Event('load'));
  frame.contentWindow.Range.prototype.getBoundingClientRect = () => ({left:40,top:50,bottom:60,width:90,height:10});
  return {win, frame, doc, messages};
}

test('selection and whole-unit copy preserve mixed LaTeX, paragraphs and long text', async t => {
  const {win,frame,doc,messages} = readerPage(t);
  const paragraph = doc.querySelector('p');
  paragraph.lastChild.textContent += '长'.repeat(1300);
  const range = doc.createRange();
  range.selectNodeContents(paragraph);
  const selection = doc.getSelection();
  selection.addRange(range);
  doc.dispatchEvent(new frame.contentWindow.MouseEvent('mouseup',{bubbles:true}));
  const context = messages.findLast(m => m.type === 'reader-context');
  assert.equal(context?.entryPath,entry);
  assert.equal(context.context.selection,'前文$x^2$后文'+'长'.repeat(1300));
  assert.equal(context.context.selectionBlockId,'b1');
  assert.ok(context.context.selectionRect.x > 0 && context.context.selectionRect.x < 1);
  assert.ok(context.context.selectionRect.y > 0 && context.context.selectionRect.y < 1);
  win.dispatchEvent(new win.MessageEvent('message',{source:win.parent,data:{type:'reader-copy-unit'}}));
  assert.equal(messages.at(-1).text, context.context.selection+'\n\n下一段');
  const partial = doc.createRange();
  const token = paragraph.querySelector('.katex-html').firstChild;
  partial.setStart(token,1);
  partial.setEnd(paragraph.lastChild,2);
  selection.removeAllRanges();
  selection.addRange(partial);
  let copied;
  const copy = new frame.contentWindow.Event('copy',{bubbles:true,cancelable:true});
  Object.defineProperty(copy,'clipboardData',{value:{setData:(_,s)=>copied=s}});
  paragraph.dispatchEvent(copy);
  assert.equal(copied,'$x^2$后文');
  partial.selectNodeContents(token);
  selection.removeAllRanges();
  selection.addRange(partial);
  paragraph.dispatchEvent(copy);
  assert.equal(copied,'x^2');
  partial.selectNode(paragraph.querySelector('.katex'));
  selection.removeAllRanges();
  selection.addRange(partial);
  doc.dispatchEvent(new frame.contentWindow.KeyboardEvent('keyup',{key:'ArrowRight',bubbles:true}));
  const formula = messages.findLast(m => m.type === 'reader-context').context;
  assert.equal(formula.selection,'x^2');
  assert.equal(formula.selectionIsFormula,true);
  assert.equal(formula.selectionPlainText,'x²');
});

test('Ctrl-wheel zooms the board and ordinary scrolling moves the paper and cards together', t => {
  const {frame, doc, messages} = readerPage(t);
  function scroll(ctrlKey) {
    const e = new frame.contentWindow.WheelEvent('wheel',{deltaY:-50,ctrlKey,clientX:20,clientY:20,bubbles:true,cancelable:true});
    doc.querySelector('p').dispatchEvent(e);
    return e;
  }
  assert.equal(scroll(false).defaultPrevented,true);
  assert.equal(messages.at(-1).gesture.kind,'pan');
  assert.equal(messages.at(-1).gesture.dy,50);
  assert.equal(scroll(true).defaultPrevented,true);
  assert.equal(messages.at(-1).gesture.kind,'zoom');
  assert.equal(messages.at(-1).gesture.dy,-50);
  assert.equal(messages.at(-1).entryPath,entry);
});

test('space-drag and middle drag pan without consuming ordinary primary drags', t => {
  const {frame,doc,messages} = readerPage(t);
  doc.documentElement.setPointerCapture = () => {};
  function pointer(type,button,x,y) {
    const e = new frame.contentWindow.PointerEvent(type,{bubbles:true,cancelable:true,pointerId:1,button,screenX:x,screenY:y});
    doc.querySelector('p').dispatchEvent(e);
    return e;
  }
  const key = (type,target) => target.dispatchEvent(new frame.contentWindow.KeyboardEvent(type,{code:'Space',bubbles:true,cancelable:true}));
  assert.equal(pointer('pointerdown',0,30,30).defaultPrevented,false);
  pointer('pointermove',0,35,45);
  assert.equal(messages.length,0);
  for (const button of [0,1]) {
    if (button === 0) key('keydown',doc.querySelector('p'));
    assert.equal(pointer('pointerdown',button,30,30).defaultPrevented,true);
    pointer('pointermove',button,35,45);
    const pan = messages.at(-1).gesture;
    assert.equal(pan.kind,'pan');
    assert.equal(pan.dx,5);
    assert.equal(pan.dy,15);
    pointer('pointerup',button,35,45);
    key('keyup',doc.querySelector('p'));
  }
  const edit = doc.createElement('textarea');
  doc.body.append(edit);
  assert.equal(key('keydown',edit),true);
  assert.equal(pointer('pointerdown',0,30,30).defaultPrevented,false);
});
