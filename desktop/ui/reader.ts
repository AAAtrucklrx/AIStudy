const address = new URL(location.href).searchParams.get('entry');
const reader = document.querySelector<HTMLIFrameElement>('#book')!;
type Command = {unitId?:string; blockId?:string; conceptId?:string};
type BookWindow = Window & { __DATA__?:{units?:Record<string,{title?:string}>; concepts?:Record<string,unknown>} };
let refresh = () => {};
let detach = () => {};
const notify = (payload: unknown) => window.parent.postMessage(payload,'*'); // file: host has an opaque origin.

function observeBook() {
  detach();
  const win = reader.contentWindow as BookWindow | null;
  const doc = reader.contentDocument;
  if (!win || !doc) return;
  const signal = new AbortController();
  const visible = new Set<HTMLElement>();
  let timer = 0;
  let last = '';
  let lastVideo:HTMLVideoElement | null = null;
  function send() {
    const unitId = doc!.documentElement.dataset.readerUnit;
    if (!unitId) return;
    const middle = win!.innerHeight / 2;
    const candidates = [...visible].map(node=>({node,box:node.getBoundingClientRect()}))
      .filter(({node,box})=>node.isConnected && box.height > 0 && box.top < win!.innerHeight && box.bottom > 0)
      .sort((a,b)=>distance(a.box,middle) - distance(b.box,middle)).slice(0,2);
    const blocks = candidates.map(({node})=>{
      // A single Markdown block can span several screens. Read the paragraph near the viewport center.
      const near = [...node.querySelectorAll<HTMLElement>('p, li, pre')].map(p=>({p,box:p.getBoundingClientRect()}))
        .filter(({box})=>box.height > 0 && box.top < win!.innerHeight && box.bottom > 0)
        .sort((a,b)=>distance(a.box,middle) - distance(b.box,middle))[0]?.p;
      return {id:node.dataset.readerBlock || '',text:(near || node).innerText.trim().slice(0,candidates.length === 1 ? 1500 : 750)};
    });
    const range = doc!.getSelection();
    let selection = range?.toString().trim() || '';
    let selectionBlockId = '';
    if (selection && range?.rangeCount) {
      const selectedRange = range.getRangeAt(0);
      const start = selectedRange.startContainer;
      const startElement = start.nodeType === 1 ? start as Element : start.parentElement;
      selectionBlockId = startElement?.closest<HTMLElement>('#content [data-reader-block]')?.dataset.readerBlock || '';
      const common = selectedRange.commonAncestorContainer;
      const element = common.nodeType === 1 ? common as Element : common.parentElement;
      const formula = element?.closest('.katex')?.querySelector('annotation[encoding="application/x-tex"]');
      if (formula?.textContent) selection = formula.textContent;
    }
    const activeVideo = lastVideo?.isConnected ? lastVideo : [...doc!.querySelectorAll('video')].find(v=>{
      const box = v.getBoundingClientRect(); return box.height > 0 && box.bottom > 0 && box.top < win!.innerHeight;
    });
    const concept = win!.location.hash.startsWith('#concept=') && doc!.querySelector('#drawer[aria-hidden="false"]')
      ? win!.location.hash.slice(9) : '';
    const context = {unitId,title:win!.__DATA__?.units?.[unitId]?.title || doc!.querySelector('#reader-current-unit')?.textContent || unitId,
      blocks,selection:selection.slice(0,1000),selectionBlockId,concept,videoTime:activeVideo ? Math.floor(activeVideo.currentTime) : null};
    const serialized = JSON.stringify(context);
    if (serialized !== last) { last = serialized; notify({type:'reader-context',context}); }
  }
  function schedule() {
    clearTimeout(timer);
    timer = window.setTimeout(send,300);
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
  doc.addEventListener('selectionchange',schedule,{signal:signal.signal});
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
  detach = () => {signal.abort(); redraw.disconnect(); intersection.disconnect(); clearTimeout(timer);};
  watchBlocks();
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
  if (command.blockId) {
    const target = [...doc.querySelectorAll<HTMLElement>('#content [data-reader-block]')].find(n=>n.dataset.readerBlock === command.blockId);
    if (!target) throw Error('本单元没有对应正文块');
    for (let p:HTMLElement | null=target; p; p=p.parentElement) if (p.tagName === 'DETAILS') (p as HTMLDetailsElement).open = true;
    if (!target.getClientRects().length) throw Error('该正文块当前未显示');
    target.scrollIntoView({block:'center'});
    target.classList.add('reader-source-highlight');
    setTimeout(()=>target.classList.remove('reader-source-highlight'),1700);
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
  if (event.source !== window.parent || data?.type !== 'reader-control' || typeof data.requestId !== 'string') return;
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
