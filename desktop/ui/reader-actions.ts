// Loaded by the desktop reader shell. Imported books and the offline reader stay independent.
type ReadPassage = (range: Range) => {text: string; isFormula: boolean};
const passageSelector = '.katex-display, .example, .example-inline, .theorem, p, li, pre, [data-reader-block]';

// Measure neighboring ink, not full-width paragraph boxes, so a short heading
// leaves usable space on the same line. Limit work even in a book-length unit.
function neighboringLines(range: Range, box: DOMRect, doc: Document, win: Window) {
  const walker = doc.createTreeWalker(doc.getElementById('content')!, NodeFilter.SHOW_TEXT);
  const nodes = new Set<Node>([range.startContainer,range.endContainer]);
  for (const direction of ['previousNode','nextNode'] as const) {
    walker.currentNode = direction === 'previousNode' ? range.startContainer : range.endContainer;
    for (let i=0; i<36; i++) {
      const node = walker[direction]();
      if (!node) break;
      if (node.textContent?.trim()) nodes.add(node);
    }
  }
  const probe = doc.createRange();
  const lines: {left:number; top:number; right:number; bottom:number}[] = [];
  for (const node of nodes) {
    if (node.nodeType !== Node.TEXT_NODE || node.parentElement?.closest('annotation,.katex-mathml,script,style')) continue;
    probe.selectNodeContents(node);
    for (const rect of probe.getClientRects?.() ?? []) {
      const nearby = Math.min(Math.abs(rect.bottom - box.top), Math.abs(rect.top - box.bottom)) < 150;
      if (nearby && rect.width && rect.height) lines.push({left:rect.left / win.innerWidth, right:rect.right / win.innerWidth,
        top:rect.top / win.innerHeight, bottom:rect.bottom / win.innerHeight});
    }
  }
  return lines;
}

function bindReaderActions(doc: Document, signal: AbortSignal, notifyHost: (payload: object) => void,
                           readPassage: ReadPassage, selectedRange: () => Range | undefined) {
  const win = doc.defaultView!;
  const style = doc.createElement('style');
  style.textContent = `
    #desktop-block-tools { position:absolute; z-index:8; display:flex; flex-direction:column; gap:1px;
      padding:2px; border:1px solid #cbd8ce; border-radius:8px; background:#fff;
      box-shadow:0 2px 6px #213f3012; user-select:none; }
    #desktop-block-tools[hidden] {display:none}
    #desktop-block-tools button { display:grid; place-items:center; width:23px; height:23px; padding:0;
      color:#476658; background:transparent; border:0; border-radius:5px; cursor:pointer; }
    #desktop-block-tools button:is(:hover,:focus-visible) {color:#163e2b; background:#e6eee9}
    #desktop-block-tools svg {width:14px; height:14px; fill:none; stroke:currentColor; stroke-width:1.6;
      stroke-linecap:round; stroke-linejoin:round; pointer-events:none}
  `;
  doc.head.append(style);
  const tools = doc.createElement('div');
  tools.id = 'desktop-block-tools';
  tools.hidden = true;
  tools.setAttribute('role','group');
  tools.setAttribute('aria-label','正文块操作');
  doc.body.append(tools);
  let hovered: HTMLElement | null = null, hideTimer = 0;
  const hide = () => { hovered = null; tools.hidden = true; };
  function position() {
    if (!hovered?.isConnected || !hovered.getClientRects().length) return hide();
    const box = hovered.getBoundingClientRect();
    const left = box.left >= 33 ? box.left - 31 : Math.min(win.innerWidth - 32, box.right + 3);
    tools.style.left = Math.max(2, left + win.scrollX) + 'px';
    tools.style.top = Math.max(0, box.top + win.scrollY) + 'px';
  }
  for (const [action, label, path] of [
    ['copy','复制本块','M8 7h9v12H8z M5 15H3V3h10v2'],
    ['excerpt','贴到白板','M9 4H4v13h12v-5 M11 3h7v7 M18 3l-9 9']
  ]) {
    const button = doc.createElement('button');
    button.type = 'button';
    button.title = label;
    button.setAttribute('aria-label',label);
    button.innerHTML = '<svg viewBox="0 0 21 21" aria-hidden="true"><path d="' + path + '"/></svg>';
    button.onmousedown = event => event.preventDefault();
    button.onclick = event => {
      if (!event.isTrusted || !hovered) return;
      const range = doc.createRange();
      range.selectNodeContents(hovered);
      const {text,isFormula} = readPassage(range);
      if (!text) return;
      if (action === 'copy') {
        // Use this trusted click's native copy permission without giving book messages
        // an endpoint for overwriting the system clipboard.
        const copyBlock = (event:ClipboardEvent) => {
          event.clipboardData?.setData('text/plain',text);
          event.preventDefault(); event.stopImmediatePropagation();
        };
        doc.addEventListener('copy',copyBlock,true);
        try { notifyHost({type:'reader-block-copied',ok:doc.execCommand('copy')}); }
        finally { doc.removeEventListener('copy',copyBlock,true); }
        return;
      }
      notifyHost({type:'reader-block-action', action, text, isFormula,
        unitId:doc.documentElement.dataset.readerUnit, blockId:hovered.closest<HTMLElement>('[data-reader-block]')?.dataset.readerBlock || '',
        paperY:hovered.getBoundingClientRect().top + win.scrollY});
    };
    tools.append(button);
  }
  doc.addEventListener('pointermove', event => {
    const target = event.target as Element;
    if (!target.closest) return;
    win.clearTimeout(hideTimer);
    if (tools.contains(target)) return;
    if (hovered && !tools.hidden) {
      const box = tools.getBoundingClientRect();
      if (event.clientX >= box.left - 4 && event.clientX <= box.right + 5 &&
          event.clientY >= box.top - 3 && event.clientY <= box.bottom + 3) return;
    }
    const block = target.closest<HTMLElement>(passageSelector);
    if (!block || !doc.getElementById('content')?.contains(block) || doc.documentElement.hasAttribute('data-board-hand')) {
      hideTimer = win.setTimeout(hide,140);
      return;
    }
    if (block === hovered && !tools.hidden) return;
    hovered = block; tools.hidden = false; position();
  },{signal});
  doc.addEventListener('pointerout', event => { if (!event.relatedTarget) hide(); },{signal});
  win.addEventListener('resize',position,{signal});
  doc.addEventListener('paste', event => {
    if ((event.target as Element)?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"])') ||
        !event.isTrusted || !event.clipboardData) return;
    const image = [...event.clipboardData.items].find(item => item.type.startsWith('image/'))?.getAsFile();
    const text = event.clipboardData.getData('text/plain');
    if (!image && !text) return;
    event.preventDefault();
    // A structured-cloned File keeps the original bytes even once the paste event ends.
    notifyHost({type:'reader-paste',unitId:doc.documentElement.dataset.readerUnit, text, image});
  },{signal});

  // Chromium delivers events to the outer renderer once the pointer crosses
  // this frame. Hand off the excerpt while the original range is still intact.
  let drag: {id:number; x:number; y:number; moved:boolean} | undefined;
  function clearDrag() {
    const current = drag;
    drag = undefined;
    doc.documentElement.style.cursor = '';
    if (current && doc.documentElement.hasPointerCapture(current.id)) doc.documentElement.releasePointerCapture(current.id);
  }
  window.addEventListener('message',event => {
    if (event.source !== window.parent) return;
    if (event.data?.type === 'reader-drag-finished') clearDrag();
    if (event.data?.type === 'reader-pointer-away' || event.data?.type === 'paper-viewport') hide();
  },{signal});
  doc.addEventListener('pointerdown', event => {
    clearDrag();
    if (event.button !== 0 || event.defaultPrevented || event.shiftKey || event.ctrlKey || event.metaKey ||
        (event.target as Element)?.closest?.('button,a,input,textarea,[contenteditable]')) return;
    const range = selectedRange();
    if (!range || ![...range.getClientRects()].some(box => event.clientX >= box.left && event.clientX <= box.right &&
        event.clientY >= box.top && event.clientY <= box.bottom)) return;
    event.preventDefault();
    drag = {id:event.pointerId,x:event.clientX,y:event.clientY,moved:false};
    doc.documentElement.setPointerCapture(event.pointerId);
    const {text,isFormula} = readPassage(range);
    const start = range.startContainer;
    const element = start.nodeType === Node.ELEMENT_NODE ? start as Element : start.parentElement;
    notifyHost({type:'reader-block-action',action:'drag-start',text,isFormula,unitId:doc.documentElement.dataset.readerUnit,
      blockId:element?.closest<HTMLElement>('[data-reader-block]')?.dataset.readerBlock || ''});
  },{signal});
  doc.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return;
    if (Math.hypot(event.clientX - drag.x,event.clientY - drag.y) > 4 && !drag.moved) {
      drag.moved = true;
      doc.documentElement.style.cursor = 'copy';
    }
  },{signal});
  const release = (event: PointerEvent) => {
    if (!drag || drag.id !== event.pointerId) return;
    const moved = drag.moved;
    clearDrag();
    if (!moved && event.type === 'pointerup') doc.getSelection()?.collapseToEnd();
    notifyHost({type:'reader-drag-ended', drop:event.type === 'pointerup' && moved,
      dropX:event.clientX / win.innerWidth, dropY:event.clientY / win.innerHeight});
  };
  for (const event of ['pointerup','pointercancel'] as const) doc.addEventListener(event,release,{signal});
  signal.addEventListener('abort',() => {win.clearTimeout(hideTimer); tools.remove(); style.remove();},{once:true});
}
