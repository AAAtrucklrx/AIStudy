import type { Source } from './board.js';
type BookLocation = { bookId: string; version: string; entry: string; origin: string };
type Point = {x:number; y:number};
type Placement = {paperY?:number; clientPoint?:Point};
type Line = {left:number; right:number; top:number; bottom:number};
type Context = { unitId: string; selection: string; selectionBlockId: string; selectionIsFormula?: boolean; selectionPlainText?: string; paperY?:number; selectionRect?: {x:number; y:number; top:number; left:number; right:number; lines:Line[]} };
export interface SelectionAPI {
  copyText(text: string): Promise<void>;
  submitFeedback(value: {book_id:string; version:string; entry:string; unit_id:string; block_id:string; selected_text:string; note:string}): Promise<number>;
}

export function initSelection(api: SelectionAPI, excerpt: (source: Source, markdown: string, placement: Placement) => Promise<unknown> | void) {
  const el = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  const tools = el('selection-tools'), frame = el<HTMLIFrameElement>('reader-host');
  const dialog = el<HTMLDialogElement>('feedback-dialog'), form = el<HTMLFormElement>('feedback-form');
  const note = el<HTMLTextAreaElement>('feedback-note');
  let reader: BookLocation | null = null, source: Source | null = null;
  let report: {reader:BookLocation; source: Source} | null = null;
  let awaitingCopy = false, selectedFormula = false;
  const viewport = el('board-viewport'), pin = el<HTMLButtonElement>('excerpt-selection');
  const copySource = el<HTMLButtonElement>('copy-selection'), copyPlain = el<HTMLButtonElement>('copy-selection-text');
  let selected: Context | null = null, noticeTimer = 0;
  function status(message: string) {
    const node = el('reader-action-status');
    clearTimeout(noticeTimer);
    node.textContent = message;
    node.hidden = false;
    noticeTimer = window.setTimeout(() => { node.hidden = true; },2800);
  }
  async function copy(text: string) {
    try { await api.copyText(text); status('已复制'); }
    catch (error) { status(String(error)); }
  }
  function placeToolbar() {
    const point = selected?.selectionRect;
    if (!source || !point) { tools.hidden = true; return; }
    const box = frame.getBoundingClientRect(), view = viewport.getBoundingClientRect();
    const top = box.top + point.top * box.height, bottom = box.top + point.y * box.height;
    const left = box.left + point.left * box.width, right = box.left + point.right * box.width;
    tools.hidden = !(top < view.bottom && bottom > view.top && left < view.right && right > view.left);
    if (tools.hidden) return;
    const width = tools.offsetWidth, height = tools.offsetHeight;
    const clamp = (value:number,min:number,max:number) => Math.max(min,Math.min(max,value));
    const ideal = (Math.max(view.left,left) + Math.min(view.right,right) - width) / 2;
    const minX = Math.max(view.left + 4,left - width + 12);
    const maxX = Math.min(view.right - width - 4,right - 12);
    const lines = point.lines.map(r => ({left:box.left + r.left*box.width, right:box.left + r.right*box.width,
      top:box.top + r.top*box.height, bottom:box.top + r.bottom*box.height}));
    let best: {x:number; y:number; cost:number} | undefined;
    for (const side of [top - height - 7,bottom + 7]) {
      const y = clamp(side,view.top + 3,view.bottom - height - 3);
      const nearby = lines.filter(r => r.bottom + 2 > y && r.top - 2 < y + height);
      const candidates = [ideal,...nearby.flatMap(r => [r.right + 5,r.left - width - 5])];
      for (const candidate of candidates) {
        const x = clamp(clamp(candidate,minX,maxX),view.left + 4,view.right - width - 4);
        const ink = nearby.reduce((area,r) => area +
          Math.max(0,Math.min(x + width,r.right + 2) - Math.max(x,r.left - 2)) *
          Math.max(0,Math.min(y + height,r.bottom + 2) - Math.max(y,r.top - 2)),0);
        const cost = ink + Math.abs(y - side)*width + Math.abs(x - ideal)*.05;
        if (!best || cost < best.cost) best = {x,y,cost};
      }
    }
    tools.style.left = best!.x + 'px';
    tools.style.top = best!.y + 'px';
  }
  window.addEventListener('pointerover',event => {
    if (reader && event.target !== frame) frame.contentWindow?.postMessage({type:'reader-pointer-away'},reader.origin);
  });
  window.addEventListener('board-view-changed',placeToolbar);
  window.addEventListener('resize',placeToolbar);

  tools.onpointerdown = event => event.preventDefault();
  copySource.onclick = () => { if (source) void copy(source.quote); };
  copyPlain.onclick = () => { if (selected?.selectionPlainText) void copy(selected.selectionPlainText); };
  el('copy-unit').onclick = () => {
    if (!reader) return;
    awaitingCopy = true;
    frame.contentWindow?.postMessage({type:'reader-copy-unit'}, reader.origin);
  };
  async function placeExcerpt(ref: Source, formula: boolean, placement: Placement) {
    try { await excerpt(ref, formula ? '$$\n' + ref.quote + '\n$$' : ref.quote,placement); }
    catch (error) { status(String(error)); }
  }
  function isBlank(point: Point) {
    const target = document.elementFromPoint(point.x,point.y);
    return target === viewport || target === el('board-world');
  }
  let fromReader: {ref:Source; formula:boolean} | undefined;
  function finishReaderDrag(point?:Point) {
    if (!fromReader) return;
    const {ref,formula} = fromReader;
    fromReader = undefined;
    viewport.classList.remove('excerpt-drop');
    if (reader) frame.contentWindow?.postMessage({type:'reader-drag-finished'},reader.origin);
    if (point && isBlank(point)) void placeExcerpt(ref,formula,{clientPoint:point});
  }
  window.addEventListener('pointerup', event => finishReaderDrag({x:event.clientX,y:event.clientY}),true);
  window.addEventListener('pointerdown', () => finishReaderDrag(),true);
  window.addEventListener('pointercancel', () => finishReaderDrag(),true);
  window.addEventListener('blur', () => finishReaderDrag());
  window.addEventListener('keydown',event => { if (event.key === 'Escape') finishReaderDrag(); });
  let drag: {id:number; start:Point; ref:Source; formula:boolean; moved:boolean} | undefined;
  let ignoreClick = false;
  pin.onpointerdown = event => {
    if (!source || event.button !== 0) return;
    ignoreClick = false;
    drag = {id:event.pointerId, start:{x:event.clientX,y:event.clientY}, ref:source, formula:selectedFormula, moved:false};
    pin.setPointerCapture(event.pointerId);
  };
  pin.onpointermove = event => {
    if (!drag || drag.id !== event.pointerId) return;
    if (Math.hypot(event.clientX - drag.start.x,event.clientY - drag.start.y) > 4) {
      drag.moved = true;
      pin.style.cursor = isBlank({x:event.clientX,y:event.clientY}) ? 'copy' : 'grabbing';
    }
  };
  const endDrag = (event: PointerEvent) => {
    if (!drag || drag.id !== event.pointerId) return;
    const {ref,formula,moved} = drag;
    drag = undefined; pin.style.cursor = ''; ignoreClick = moved;
    const clientPoint = {x:event.clientX,y:event.clientY};
    if (moved && event.type === 'pointerup' && isBlank(clientPoint)) void placeExcerpt(ref,formula,{clientPoint});
  };
  pin.onpointerup = pin.onpointercancel = pin.onlostpointercapture = endDrag;
  pin.onclick = event => {
    if (source && (!ignoreClick || event.detail === 0)) void placeExcerpt(source,selectedFormula,{paperY:selected?.paperY});
    ignoreClick = false;
  };
  el('report-selection').onclick = () => {
    if (!reader || !source) return;
    report = {reader, source};
    el('feedback-quote').textContent = source.quote;
    note.value = ''; el('feedback-status').textContent = '';
    dialog.showModal(); note.focus();
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const current = report, message = note.value.trim();
    if (!current || !message) return;
    const button = form.querySelector<HTMLButtonElement>('[type=submit]')!;
    if (button.disabled) return;
    button.disabled = true;
    try {
      const {reader,source} = current;
      const id = await api.submitFeedback({ book_id:reader.bookId, version:reader.version, entry:reader.entry,
        unit_id:source.unitId, block_id:source.blockId, selected_text:source.quote.slice(0,4000), note:message });
      if (report === current) { dialog.close(); status('反馈已提交，编号 ' + id + '。'); }
    } catch (error) { if (report === current) el('feedback-status').textContent = error instanceof Error ? error.message : String(error); }
    finally { button.disabled = false; }
  };
  return {
    bind(next: BookLocation | null) {
      finishReaderDrag();
      reader = next; source = report = selected = null; drag = undefined; tools.hidden = true; awaitingCopy = false;
      el('reader-action-status').hidden = true;
      if (dialog.open) dialog.close();
    },
    update(context: Context) {
      if (fromReader && fromReader.ref.unitId !== context.unitId) finishReaderDrag();
      selectedFormula = context.selectionIsFormula === true;
      source = reader && context.selection ? { entry: reader.entry, unitId: context.unitId, blockId: context.selectionBlockId, quote: context.selection } : null;
      selected = context;
      copySource.textContent = selectedFormula ? '复制 LaTeX' : '复制';
      copyPlain.hidden = !selectedFormula;
      placeToolbar();
    },
    blockAction(data: {action:string; unitId:string; blockId:string; text:string; isFormula:boolean; paperY?:number}) {
      if (!reader || typeof data.text !== 'string' || !data.text || data.unitId !== selected?.unitId || typeof data.blockId !== 'string') return;
      const ref = {entry:reader.entry, unitId:data.unitId, blockId:data.blockId, quote:data.text};
      if (data.action === 'excerpt' && Number.isFinite(data.paperY)) void placeExcerpt(ref,data.isFormula,{paperY:data.paperY});
      if (data.action === 'drag-start') {
        fromReader = {ref,formula:data.isFormula};
        viewport.classList.add('excerpt-drop');
      }
    },
    endReaderDrag(data: {drop:boolean; dropX:number; dropY:number}) {
      const rect = frame.getBoundingClientRect();
      const point = data.drop && Number.isFinite(data.dropX) && Number.isFinite(data.dropY)
        ? {x:rect.left + rect.width * data.dropX, y:rect.top + rect.height * data.dropY} : undefined;
      finishReaderDrag(point);
    },
    blockCopied(ok: boolean) { status(ok ? '已复制' : '复制失败，请重试'); },
    copied(text: unknown) {
      if (!awaitingCopy) return;
      awaitingCopy = false;
      if (typeof text === 'string' && text) void copy(text);
      else status('当前章节没有可复制的正文。');
    }
  };
}
