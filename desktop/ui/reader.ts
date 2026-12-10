const address = new URL(location.href).searchParams.get('entry');
const reader = document.querySelector<HTMLIFrameElement>('#book')!;
type Command = {unitId?:string; blockId?:string; conceptId?:string; quote?:string};
type BookWindow = Window & { __DATA__?:{units?:Record<string,{title?:string}>; concepts?:Record<string,unknown>} };
let refresh = () => {};
let detach = () => {};
let paperView: {top:number; bottom:number; hand:boolean} | null = null;
let syncView = () => {};
const shellHighlights = new WeakSet<Element>();

function revealInBoard(target: Element) {
  const doc = target.ownerDocument;
  notify({type:'reader-reveal',unitId:doc.documentElement.dataset.readerUnit,
    y:target.getBoundingClientRect().top + (doc.defaultView?.scrollY ?? 0)});
}
const notify = (payload: object) => window.parent.postMessage({...payload, entryPath:address},'*'); // file: host has an opaque origin.

function asElement(node: Node) {
  return node.nodeType === Node.ELEMENT_NODE ? node as Element : node.parentElement;
}

function formulaSource(element: Element | null) {
  return element?.querySelector('annotation[encoding="application/x-tex"]')?.textContent;
}

function formulaText(math: Element) {
  // MathML carries the reading order, including exponents and fractions.
  function linear(node: Element): string {
    const parts = [...node.children].filter(child => child.localName !== 'annotation').map(linear);
    if (!parts.length) return node.textContent || '';
    if (node.localName === 'mfrac') return '(' + parts[0] + ')/(' + parts[1] + ')';
    if (node.localName === 'msup') return parts[0] + '^(' + parts[1] + ')';
    if (node.localName === 'msub') return parts[0] + '_(' + parts[1] + ')';
    if (node.localName === 'msubsup') return parts[0] + '_(' + parts[1] + ')^(' + parts[2] + ')';
    if (node.localName === 'msqrt') return '√(' + parts.join('') + ')';
    return parts.join('');
  }
  const notation = math.querySelector('semantics > :not(annotation)');
  return notation ? linear(notation) : math.querySelector('.katex-html')?.textContent?.trim() || formulaSource(math) || '';
}

function readRange(original: Range) {
  if (original.collapsed) return {text:'', isFormula:false};
  const enclosing = asElement(original.commonAncestorContainer)?.closest('.katex');
  const latex = formulaSource(enclosing ?? null);
  if (latex) return {text:latex, plainText:formulaText(enclosing!), isFormula:true};
  const range = original.cloneRange();
  // Selections often start in KaTeX's visual span, after its separate MathML annotation.
  const firstMath = asElement(range.startContainer)?.closest('.katex');
  const lastMath = asElement(range.endContainer)?.closest('.katex');
  if (firstMath) range.setStartBefore(firstMath);
  if (lastMath) range.setEndAfter(lastMath);
  const content = range.cloneContents();
  const mathNodes = content.querySelectorAll('.katex');
  for (const math of mathNodes) {
    const source = formulaSource(math);
    if (!source) continue;
    const delimiter = math.closest('.katex-display') ? '$$' : '$';
    const marked = delimiter + source + delimiter;
    const plainText = formulaText(math);
    math.replaceWith(marked);
    if (mathNodes.length === 1 && content.textContent?.trim() === marked) return {text:source, plainText, isFormula:true};
  }
  for (const el of content.querySelectorAll('script,style,button,[aria-hidden="true"]')) el.remove();
  for (const br of content.querySelectorAll('br')) br.replaceWith('\n');
  for (const block of content.querySelectorAll('p,h1,h2,h3,h4,h5,h6,li,pre,tr,section,[data-reader-block]')) block.append('\n');
  return {text:(content.textContent || '').replace(/\n{3,}/g,'\n\n').trim(), isFormula:false};
}

function bodySelection(doc: Document) {
  const selection = doc.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return;
  const range = selection.getRangeAt(0);
  const main = doc.getElementById('content');
  if (main?.contains(range.startContainer) && main.contains(range.endContainer)) return range;
}

function unitText(doc: Document) {
  const main = doc.getElementById('content');
  if (!main) return '';
  const blocks = [...main.querySelectorAll('[data-reader-block]')];
  const seen = new Set<string>();
  return (blocks.length ? blocks : [main]).flatMap(block => {
    const id = block.getAttribute('data-reader-block');
    if (id && seen.has(id)) return [];
    if (id) seen.add(id);
    const range = doc.createRange();
    range.selectNodeContents(block);
    const {text,isFormula} = readRange(range);
    return text ? [isFormula ? '$' + text + '$' : text] : [];
  }).join('\n\n');
}

function bindGestures(doc: Document, win: Window, signal: AbortSignal) {
  const options = {capture:true, passive:false, signal};
  const editable = (target: EventTarget | null) =>
    (target as Element | null)?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"])');
  const position = (e: MouseEvent) => ({x:e.clientX / win.innerWidth, y:e.clientY / win.innerHeight});
  doc.addEventListener('wheel', e => {
    const zoom = e.ctrlKey || e.metaKey;
    const local = (e.target as Element)?.closest?.('textarea,select,.sidebar,.reader-popup-body,.reader-search-results,.drawer-panel,[role=dialog],video:fullscreen');
    if (!zoom && local && local.scrollHeight > local.clientHeight) return;
    e.preventDefault();
    e.stopPropagation();
    const page = paperView ? paperView.bottom - paperView.top : win.innerHeight;
    const factor = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? page : 1;
    notify({type:'board-gesture', gesture:{kind:zoom ? 'zoom' : 'pan', ...position(e),
      dx:zoom ? 0 : -e.deltaX * factor, dy:(zoom ? e.deltaY : -e.deltaY) * factor}});
  }, options);
  let space = false;
  let drag: {id:number; x:number; y:number} | null = null;
  doc.addEventListener('keydown', e => {
    if (e.code === 'Space' && !editable(e.target) && !(e.target as Element)?.closest?.('button,a[href],summary')) {
      e.preventDefault();
      space = true;
    }
  }, options);
  doc.addEventListener('keyup', e => { if (e.code === 'Space') space = false; }, options);
  win.addEventListener('blur', () => { space = false; drag = null; }, {signal});
  doc.addEventListener('pointerdown', e => {
    if (e.button !== 1 && !((space || paperView?.hand) && e.button === 0)) return;
    e.preventDefault();
    e.stopPropagation();
    drag = {id:e.pointerId, x:e.screenX, y:e.screenY};
    doc.documentElement.setPointerCapture(e.pointerId);
  }, options);
  function move(e: PointerEvent) {
    if (!drag || drag.id !== e.pointerId) return;
    e.preventDefault();
    e.stopPropagation();
    // Local coordinates move with the transformed paper. Both documents share screen coordinates.
    const dx = e.screenX - drag.x, dy = e.screenY - drag.y;
    drag.x = e.screenX;
    drag.y = e.screenY;
    if (dx || dy) notify({type:'board-gesture', gesture:{kind:'pan', ...position(e), dx, dy}});
  }
  doc.addEventListener('pointermove', move, options);
  for (const event of ['pointerup','pointercancel','lostpointercapture'] as const) {
    doc.addEventListener(event, e => {
      if (drag?.id !== e.pointerId) return;
      if (e.type === 'pointerup') move(e);
      drag = null;
    }, options);
  }
}

function observeBook() {
  detach();
  const win = reader.contentWindow as BookWindow | null;
  const doc = reader.contentDocument;
  if (!win || !doc) return;
  const signal = new AbortController();
  const shellStyle = doc.createElement('style');
  shellStyle.textContent = `
    html,body {height:auto!important; min-height:0!important; overflow:clip!important; scrollbar-width:none}
    body {display:flow-root}
    .book-page #content {min-height:0}
    html:not([data-fixed-layout]) .book-page #content {padding:30px 42px 52px}
    .book-page .bookbar {position:relative; --bookbar-height:46px; padding:0 20px; gap:12px}
    .book-page .bookbar .brand-link {font-size:15px; letter-spacing:0}
    .book-page .bookbar .book-brand {gap:8px}
    .book-page #reader-toc-toggle {width:29px; height:29px; display:grid; place-items:center; padding:0; border:0;
      border-radius:6px; background:transparent; color:inherit}
    .book-page #reader-toc-toggle:is(:hover,[aria-expanded=true]) {background:#e9f0ea}
    .book-page .bookbar .reader-breadcrumb {font-size:12px; padding-left:12px}
    .book-page .reader-breadcrumb > span[aria-hidden=true] {display:none}
    .book-page:not(:has(.reader-media-column)) #reader-compare-toggle {display:none}
    html:not([data-fixed-layout]) .book-page .unit-head {padding-bottom:16px!important; margin-bottom:24px!important}
    html:not([data-fixed-layout]) .book-page .reader-topic {margin-bottom:32px}
    html:not([data-fixed-layout]) .book-page .content .reader-topic-title {margin-bottom:16px}
    .book-page .sidebar {top:46px}
    .book-page .reader-search-panel {max-height:calc(var(--paper-height,600px) - 75px)}
    .book-page .sidebar {max-height:var(--paper-height,600px)}
    .book-page .reader-search-layer,.book-page .drawer {top:var(--paper-top,0px);height:var(--paper-height,600px);bottom:auto}
    .book-page .reader-popup {bottom:auto!important;top:calc(var(--paper-top,0px) + 14px)!important;max-height:calc(var(--paper-height,600px) - 28px)}
    .book-page #reader-return {bottom:auto;top:calc(var(--paper-top,0px) + var(--paper-height,600px) - 58px)}
    .book-page .reader-progress {display:none}
    html[data-board-hand], html[data-board-hand] * {cursor:grab!important;user-select:none!important}
    .book-page [data-reader-block].reader-source-highlight:has(.reader-source-highlight) {background:transparent;box-shadow:none}
  `;
  doc.head.append(shellStyle);
  let lastHeight = 0, measureFrame = 0;
  function measure() {
    measureFrame = 0;
    const height = Math.max(1, Math.ceil(doc!.body.getBoundingClientRect().bottom + win!.scrollY));
    if (height !== lastHeight) {
      lastHeight = height;
      notify({type:'paper-height', height});
    }
  }
  function queueMeasure() {
    if (!measureFrame) measureFrame = window.requestAnimationFrame(measure);
  }
  const size = new ResizeObserver(queueMeasure);
  size.observe(doc.body);
  const flow = new MutationObserver(records => {
    queueMeasure();
    // The offline reader highlights targets after search, reference and return actions.
    // Its internal scroll range is now zero, so move the same target in the outer canvas.
    for (const change of records) {
      if (change.attributeName !== 'class') continue;
      const node = change.target as Element;
      if (shellHighlights.has(node) || !node.classList.contains('reader-source-highlight')) continue;
      const box = node.getBoundingClientRect();
      if (paperView && box.height && (box.top < paperView.top || box.top >= paperView.bottom)) revealInBoard(node);
    }
  });
  flow.observe(doc.body, {subtree:true, childList:true, characterData:true, attributes:true,
    attributeFilter:['open','class','style','hidden','src']});
  for (const event of ['load','toggle','loadedmetadata','transitionend'])
    doc.addEventListener(event,queueMeasure,{capture:true,signal:signal.signal});
  doc.fonts?.addEventListener('loadingdone',queueMeasure,{signal:signal.signal});
  syncView = () => {
    if (!paperView) return;
    const top = Math.max(0, paperView.top);
    const bottom = Math.min(win.innerHeight, paperView.bottom);
    doc.documentElement.toggleAttribute('data-board-hand',paperView.hand);
    doc.documentElement.style.setProperty('--paper-top', top + 'px');
    doc.documentElement.style.setProperty('--paper-height', Math.max(0,bottom-top) + 'px');
    schedule();
  };
  const visible = new Set<HTMLElement>();
  let timer = 0;
  let last = '';
  let lastVideo:HTMLVideoElement | null = null;
  function send() {
    const unitId = doc!.documentElement.dataset.readerUnit;
    if (!unitId) return;
    const top = Math.max(0, paperView?.top ?? 0), bottom = Math.min(win!.innerHeight, paperView?.bottom ?? win!.innerHeight);
    const middle = (top + bottom) / 2;
    const candidates = [...visible].map(node=>({node,box:node.getBoundingClientRect()}))
      .filter(({node,box})=>node.isConnected && box.height > 0 && box.top < bottom && box.bottom > top)
      .sort((a,b)=>distance(a.box,middle) - distance(b.box,middle)).slice(0,2);
    const blocks = candidates.map(({node})=>{
      // A single Markdown block can span several screens. Read the paragraph near the viewport center.
      const near = [...node.querySelectorAll<HTMLElement>('p, li, pre')].map(p=>({p,box:p.getBoundingClientRect()}))
        .filter(({box})=>box.height > 0 && box.top < bottom && box.bottom > top)
        .sort((a,b)=>distance(a.box,middle) - distance(b.box,middle))[0]?.p;
      return {id:node.dataset.readerBlock || '',text:(near || node).innerText.trim().slice(0,candidates.length === 1 ? 1500 : 750)};
    });
    const range = bodySelection(doc!);
    const passage = range ? readRange(range) : null;
    const selection = passage?.text || '', selectionIsFormula = !!passage?.isFormula;
    const anchor = range ? asElement(range.startContainer) : null;
    const selectionBlockId = anchor?.closest<HTMLElement>('[data-reader-block]')?.dataset.readerBlock || '';
    const rect = range?.getBoundingClientRect();
    const selectionRect = rect?.height ? {
      x:(rect.left + rect.width / 2) / win!.innerWidth, y:rect.bottom / win!.innerHeight,
      left:rect.left / win!.innerWidth, right:(rect.left + rect.width) / win!.innerWidth, top:rect.top / win!.innerHeight,
      lines:neighboringLines(range!,rect,doc!,win!)
    } : null;
    const anchorBox = anchor?.closest(passageSelector)?.getBoundingClientRect();
    const paperY = anchorBox ? anchorBox.top + win!.scrollY : undefined;
    const activeVideo = lastVideo?.isConnected ? lastVideo : [...doc!.querySelectorAll('video')].find(v=>{
      const box = v.getBoundingClientRect(); return box.height > 0 && box.bottom > top && box.top < bottom;
    });
    const concept = win!.location.hash.startsWith('#concept=') && doc!.querySelector('#drawer[aria-hidden="false"]')
      ? win!.location.hash.slice(9) : '';
    const context = {unitId,title:win!.__DATA__?.units?.[unitId]?.title || doc!.querySelector('#reader-current-unit')?.textContent || unitId,
      blocks,selection,selectionIsFormula,selectionBlockId,selectionRect,paperY,selectionPlainText:passage?.plainText,concept,videoTime:activeVideo ? Math.floor(activeVideo.currentTime) : null};
    const serialized = JSON.stringify(context);
    if (serialized !== last) { last = serialized; notify({type:'reader-context',context}); }
  }
  function schedule() {
    if (!timer) timer = window.requestAnimationFrame(() => { timer = 0; send(); });
  }
  const intersection = new IntersectionObserver(records=>{
    for (const item of records) {
      if (item.isIntersecting) visible.add(item.target as HTMLElement);
      else visible.delete(item.target as HTMLElement);
    }
    schedule();
  }, { root:doc });
  function watchBlocks() {
    visible.clear();
    intersection.disconnect();
    for (const node of doc!.querySelectorAll('#content [data-reader-block]')) intersection.observe(node);
    schedule();
  }
  const redraw = new MutationObserver(watchBlocks);
  const main = doc.getElementById('content');
  if (main) redraw.observe(main,{childList:true});
  redraw.observe(doc.documentElement,{attributes:true,attributeFilter:['data-reader-unit']});
  bindGestures(doc, win, signal.signal);
  doc.addEventListener('copy', e => {
    const range = bodySelection(doc);
    if (!range || !e.clipboardData) return;
    if (!asElement(range.commonAncestorContainer)?.closest('.katex') && !range.cloneContents().querySelector('.katex')) return;
    const {text} = readRange(range);
    if (text) {
      e.clipboardData.setData('text/plain', text);
      e.preventDefault();
    }
  }, {signal:signal.signal});
  bindReaderActions(doc,signal.signal,notify,readRange,() => bodySelection(doc));
  for (const name of ['mouseup','keyup','selectionchange']) doc.addEventListener(name,send,{signal:signal.signal});
  win.addEventListener('scroll',schedule,{signal:signal.signal,passive:true});
  win.addEventListener('resize',schedule,{signal:signal.signal});
  win.addEventListener('hashchange',schedule,{signal:signal.signal});
  const videoEvent = (e:Event) => {
    const el = e.target as HTMLVideoElement;
    if (el.tagName !== 'VIDEO') return;
    lastVideo = el;
    // timeupdate may fire more often than the debounce interval during playback.
    if (e.type === 'timeupdate') send(); else schedule();
  };
  for (const event of ['play','pause','seeked','timeupdate']) doc.addEventListener(event,videoEvent,{capture:true,signal:signal.signal});
  refresh = schedule;
  detach = () => {
    signal.abort(); redraw.disconnect(); intersection.disconnect(); size.disconnect(); flow.disconnect();
    shellStyle.remove(); window.cancelAnimationFrame(timer); window.cancelAnimationFrame(measureFrame);
  };
  syncView(); queueMeasure(); watchBlocks();
}
function distance(box:DOMRect, y:number) {
  return Math.max(0,box.top - y,y - box.bottom);
}

function until(doc: Document, condition:()=>boolean) {
  if (condition()) return Promise.resolve();
  return new Promise<void>((resolve,reject)=>{
    const observer = new MutationObserver(()=>{
      if (condition()) { clearTimeout(timer); observer.disconnect(); resolve(); }
    });
    const timer = setTimeout(()=>{observer.disconnect();reject(Error('教材页面未能定位到所选内容'));},2500);
    observer.observe(doc.documentElement,{attributes:true,childList:true,subtree:true});
  });
}

async function control(command:Command) {
  const win = reader.contentWindow as BookWindow | null;
  const doc = reader.contentDocument;
  if (!win || !doc || !command || !(command.unitId || command.conceptId || command.blockId)) throw Error('未指定教材位置');
  if (command.unitId) {
    if (!win.__DATA__?.units || !Object.hasOwn(win.__DATA__.units,command.unitId)) throw Error('本章节没有该单元');
    if (doc.documentElement.dataset.readerUnit !== command.unitId || win.location.hash.startsWith('#concept=')) {
      win.location.hash = '#/' + encodeURIComponent(command.unitId);
      await until(doc,()=>doc.documentElement.dataset.readerUnit === command.unitId && !doc.querySelector('#drawer[aria-hidden="false"]'));
    }
  }
  if (command.blockId || command.quote) {
    const target = command.blockId
      ? [...doc.querySelectorAll<HTMLElement>('#content [data-reader-block]')].find(n=>n.dataset.readerBlock === command.blockId)
      : doc.getElementById('content');
    if (!target) throw Error('本单元没有对应正文块');
    const firstLine = command.quote?.trim().split(/\n/)[0];
    let passage = target;
    if (firstLine) {
      const parts = [...target.querySelectorAll<HTMLElement>('p,li,pre,.katex-display,h1,h2,h3,h4,h5,h6')];
      const exact = parts.find(part => {
        const range = doc.createRange();
        range.selectNodeContents(part);
        return readRange(range).text.includes(firstLine);
      });
      if (!exact && !command.blockId) throw Error('本节没有找到摘录的原文。');
      passage = exact ?? target;
    }
    for (let ancestor:HTMLElement | null=passage; ancestor; ancestor=ancestor.parentElement) {
      if (ancestor.tagName === 'DETAILS') (ancestor as HTMLDetailsElement).open = true;
    }
    if (!passage.getClientRects().length) throw Error('该正文块当前未显示');
    revealInBoard(passage);
    for (const el of new Set(command.blockId ? [target,passage] : [passage])) {
      shellHighlights.add(el);
      el.classList.add('reader-source-highlight');
      setTimeout(() => { shellHighlights.delete(el); el.classList.remove('reader-source-highlight'); },1700);
    }
  }
  if (command.conceptId) {
    if (!win.__DATA__?.concepts || !Object.hasOwn(win.__DATA__.concepts,command.conceptId)) throw Error('本章节没有该概念');
    win.location.hash = '#concept=' + encodeURIComponent(command.conceptId);
    await until(doc,()=>!!doc.querySelector('#drawer[aria-hidden="false"]'));
  }
  refresh();
}

window.addEventListener('message', async event=>{
  const data = event.data;
  if (event.source !== window.parent) return;
  if (data?.type === 'paper-viewport') {
    if (Number.isFinite(data.top) && Number.isFinite(data.bottom)) {
      paperView = {top:data.top, bottom:data.bottom, hand:data.hand === true};
      syncView();
    }
    return;
  }
  if (data?.type === 'reader-copy-unit') {
    notify({type:'reader-unit-text', text:reader.contentDocument ? unitText(reader.contentDocument) : ''});
    return;
  }
  if (data?.type !== 'reader-control' || typeof data.requestId !== 'string') return;
  try {
    await control(data.command);
    notify({type:'reader-controlled',requestId:data.requestId,ok:true});
  } catch (e) {
    notify({type:'reader-controlled',requestId:data.requestId,ok:false,error:e instanceof Error ? e.message : String(e)});
  }
});

if (address && address.startsWith('/library/') && new URL(address, location.origin).origin === location.origin) {
  const target = new URL(address,location.origin);
  const book = decodeURIComponent(target.pathname.split('/')[2]);
  // The original reader records the last path for each book. Restore only the selected entry.
  if (!target.hash) {
    try {
      const saved = JSON.parse(localStorage.getItem('aifs:last:'+book) || 'null');
      if (typeof saved?.href === 'string') {
        const url = new URL(saved.href,location.origin);
        if (url.origin === target.origin && url.pathname === target.pathname && typeof saved.unit === 'string') target.hash = '#/'+encodeURIComponent(saved.unit);
      }
    } catch { /* Malformed old position cannot prevent opening the selected chapter. */ }
  }
  reader.addEventListener('load',observeBook);
  reader.src = target.href;
} else {
  document.body.textContent = '教材地址无效，请返回书架重新打开。';
}
