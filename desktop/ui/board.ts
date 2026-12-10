import { renderMarkdown } from './markdown.js';
import { citationCommand, type Command } from './citation.js';

export interface Source { entry: string; unitId: string; blockId: string; quote: string }
interface Point { x: number; y: number }
export type ExcerptPlacement = { paperY?: number; clientPoint?: Point };
interface Viewport extends Point { scale: number }
interface Card extends Point {
  id: string; kind: 'note' | 'image' | 'excerpt' | 'ai'; w: number; h: number;
  title: string; markdown: string; citations?: string[]; imageAsset?: string; source?: Source;
  createdAt: number; updatedAt: number;
}
interface Edge { id: string; from: string; to: string; label: string }
interface Board {
  schemaVersion: 1; bookId: string; unitId: string; viewport: Viewport;
  cards: Card[]; edges: Edge[]; strokes: unknown[];
}
export interface BoardAPI {
  loadBoard(bookId: string, unitId: string): Promise<Board>;
  saveBoard(board: Board): Promise<unknown>;
  saveBoardImage(bookId: string, bytes: Uint8Array): Promise<string>;
  readBoardImage(bookId: string, path: string): Promise<string>;
  exportBoards(bookId: string): Promise<unknown>;
  importBoards(bookId: string): Promise<boolean>;
}
export interface BoardGesture extends Point { kind: 'zoom' | 'pan'; dx: number; dy: number }

export function worldPoint(view: Viewport, margin: number, point: Point): Point {
  return { x: (point.x - margin - view.x) / view.scale, y: (point.y - view.y) / view.scale };
}
export function zoomAt(view: Viewport, margin: number, point: Point, requested: number): Viewport {
  const scale = Math.max(0.35, Math.min(2.5, requested));
  const anchor = worldPoint(view, margin, point);
  return { x: point.x - margin - anchor.x * scale, y: point.y - anchor.y * scale, scale };
}

const id = <T extends HTMLElement = HTMLElement>(name: string) => document.getElementById(name) as T;
const message = (e: unknown) => e instanceof Error ? e.message : String(e);
function button(label: string, title?: string) {
  const node = document.createElement('button');
  node.type = 'button'; node.textContent = label;
  if (title) { node.title = title; node.setAttribute('aria-label', title); }
  return node;
}
function curve(start: Point, end: Point) {
  const bend = Math.max(48, Math.abs(end.x - start.x) / 2);
  return 'M ' + start.x + ' ' + start.y + ' C ' + (start.x + bend) + ' ' + start.y + ', ' +
    (end.x - bend) + ' ' + end.y + ', ' + end.x + ' ' + end.y;
}
function connection(from: Card, to: Card) {
  const a = {x:from.x + from.w / 2, y:from.y + from.h / 2};
  const b = {x:to.x + to.w / 2, y:to.y + to.h / 2};
  const dx = b.x - a.x, dy = b.y - a.y;
  if (Math.abs(dx) / (from.w + to.w) >= Math.abs(dy) / (from.h + to.h)) {
    a.x += Math.sign(dx) * from.w / 2;
    b.x -= Math.sign(dx) * to.w / 2;
    const middle = (a.x + b.x) / 2;
    return `M ${a.x} ${a.y} C ${middle} ${a.y} ${middle} ${b.y} ${b.x} ${b.y}`;
  }
  a.y += Math.sign(dy) * from.h / 2;
  b.y -= Math.sign(dy) * to.h / 2;
  const middle = (a.y + b.y) / 2;
  return `M ${a.x} ${a.y} C ${a.x} ${middle} ${b.x} ${middle} ${b.x} ${b.y}`;
}
const label = { note: '笔记', excerpt: '正文摘录', ai: '伴学回答', image: '图片' };

// Keep in-flight work attached to its source document while the reader navigates.
export class BoardPersistence {
  private dirty = new Map<string, {board:Board; error?:string}>();
  private writes = Promise.resolve();
  private pastes = new Map<Promise<void>, Board>();
  constructor(private write:(board:Board)=>Promise<unknown>, private failed:(board:Board, reason:string)=>void) {}
  private key(bookId:string, unitId:string) { return JSON.stringify([bookId,unitId]); }
  draft(bookId:string,unitId:string) { return this.dirty.get(this.key(bookId,unitId))?.board; }

  save(board:Board) {
    const name = this.key(board.bookId, board.unitId), draft:{board:Board; error?:string} = {board};
    this.dirty.set(name,draft);
    this.writes = this.writes.then(async () => {
      if (this.dirty.get(name) !== draft) return;
      try {
        await this.write(board);
        if (this.dirty.get(name) === draft) this.dirty.delete(name);
      } catch (e) {
        draft.error = message(e);
        this.failed(board,draft.error);
      }
    });
    return this.writes;
  }

  async pasteImage(board:Board, point:Point, storeImage:()=>Promise<string>, added:(card:Card)=>void) {
    const run = (async () => {
      const imageAsset = await storeImage(), now = Date.now();
      const card:Card = {id:'c-' + crypto.randomUUID(),kind:'image',title:label.image,markdown:'',imageAsset,
        ...point,w:320,h:200,createdAt:now,updatedAt:now};
      board.cards.push(card);
      try { added(card); } finally { await this.save(board); }
    })();
    this.pastes.set(run,board);
    try { await run; } finally { this.pastes.delete(run); }
  }

  async waitForUnit(bookId:string,unitId:string) {
    const previous = [...this.pastes].filter(([,b])=>b.bookId === bookId && b.unitId === unitId);
    await Promise.allSettled(previous.map(([promise])=>promise));
    await this.writes;
  }

  async flush(bookId?:string) {
    const pastes = [...this.pastes].filter(([,b])=>!bookId || b.bookId === bookId);
    await Promise.all(pastes.map(([promise])=>promise));
    await this.writes;
    for (const {board} of [...this.dirty.values()]) {
      if (!bookId || bookId === board.bookId) await this.save(board);
    }
    const remaining = [...this.dirty.values()].find(({board})=>!bookId || bookId === board.bookId);
    if (remaining) throw Error('白板尚未保存。' + (remaining.error || '请重试。'));
  }
}

interface PaperView { top: number; bottom: number; hand: boolean }
const paperTop = 22;

export function initBoard(api: BoardAPI, follow: (command: Command) => Promise<void>, sendView: (view: PaperView) => void) {
  const viewport = id('board-viewport'), world = id('board-world'), frame = id('reader-host');
  const cards = id('board-cards'), edges = document.getElementById('board-edges') as unknown as SVGSVGElement;
  const status = id('board-status'), retry = id<HTMLButtonElement>('board-retry');
  const controls = ['board-select','board-hand','board-zoom-out','board-scale','board-zoom-in','board-center','board-note'].map(name => id<HTMLButtonElement>(name));
  let active: Board | undefined;
  let target: { bookId: string; unitId: string } | undefined, loading = Promise.resolve();
  let version = 0, busy = false, space = false;
  let hand = false;
  let lastPointer: Point | undefined;
  const home = (): Viewport => ({ x: 0, y: 0, scale: 1 });
  const margin = () => Math.min(40, viewport.clientWidth * .035);
  const center = () => ({ x: viewport.clientWidth / 2, y: viewport.clientHeight / 2 - paperTop });
  function notice(text: string, action?: () => void) {
    status.textContent = text; status.hidden = !text;
    retry.hidden = !action; retry.onclick = action || null;
  }
  const persistence = new BoardPersistence(board=>api.saveBoard(board), (board,reason)=>{
    if (board === active) notice('白板保存失败。' + reason, () => { notice(''); void persistence.save(board); });
  });
  const save = (board = active) => board ? persistence.save(board) : Promise.resolve();
  function screenPoint(x: number, y: number) {
    const box = viewport.getBoundingClientRect();
    return { x: x - box.left, y: y - box.top - paperTop };
  }
  function layout() {
    const view = active?.viewport ?? home();
    const x = margin() + view.x, y = paperTop + view.y;
    world.style.transform = `translate(${x}px, ${y}px) scale(${view.scale})`;
    viewport.style.backgroundPosition = `${x}px ${y}px`;
    viewport.style.backgroundSize = `${18 * view.scale}px ${18 * view.scale}px`;
    id('board-scale').textContent = Math.round(view.scale * 100) + '%';
    sendView({top: -y / view.scale, bottom: (viewport.clientHeight - y) / view.scale, hand: hand || space});
    window.dispatchEvent(new Event('board-view-changed'));
  }
  new ResizeObserver(layout).observe(viewport);
  function availability() {
    for (const control of controls) control.disabled = !active || busy;
    id<HTMLButtonElement>('board-export').disabled = id<HTMLButtonElement>('board-import').disabled = busy || !target;
  }
  function position(node: HTMLElement, card: Card) {
    Object.assign(node.style, { left: card.x + 'px', top: card.y + 'px', width: card.w + 'px', height: card.h + 'px' });
  }
  function drawEdges() {
    edges.replaceChildren();
    if (!active) return;
    const items = new Map(active.cards.map(card => [card.id, card]));
    for (const edge of active.edges) {
      const from = items.get(edge.from), to = items.get(edge.to);
      if (!from || !to) continue;
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      line.classList.add('board-edge');
      line.dataset.edgeId = edge.id;
      line.setAttribute('role','button'); line.setAttribute('tabindex','0'); line.setAttribute('aria-label','删除连线');
      line.setAttribute('d', connection(from,to));
      const remove = () => {
        if (!active || busy) return;
        active.edges = active.edges.filter(item => item !== edge); drawEdges(); void save();
      };
      line.onclick = remove;
      line.onkeydown = e => { if (['Enter',' ','Delete'].includes(e.key)) { e.preventDefault(); remove(); } };
      edges.append(line);
    }
  }

  // Capture on the outer document so a drag can cross the textbook iframe.
  function drag(event: PointerEvent, move: (dx: number, dy: number, e: PointerEvent) => void,
                end: (e: PointerEvent, cancelled: boolean) => void) {
    const handle = event.currentTarget as HTMLElement;
    const start = { x: event.clientX, y: event.clientY }, token = version;
    event.preventDefault(); event.stopPropagation();
    handle.setPointerCapture(event.pointerId);
    viewport.classList.add('dragging');
    const events = new AbortController();
    handle.addEventListener('pointermove', e => {
      if (e.pointerId === event.pointerId && token === version) move(e.clientX - start.x, e.clientY - start.y, e);
    }, { signal: events.signal });
    const finish = (e: PointerEvent) => {
      if (e.pointerId !== event.pointerId) return;
      events.abort(); viewport.classList.remove('dragging');
      if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
      if (token === version) {
        if (e.type === 'pointerup') move(e.clientX - start.x, e.clientY - start.y, e);
        end(e, e.type !== 'pointerup');
      }
    };
    for (const type of ['pointerup','pointercancel','lostpointercapture'] as const) handle.addEventListener(type, finish, { signal: events.signal });
  }

  function renderCard(card: Card) {
    const board = active!;
    const article = document.createElement('article');
    article.className = 'board-card'; article.dataset.cardId = card.id; article.dataset.kind = card.kind;
    position(article, card);
    const header = document.createElement('header'), heading = document.createElement('h3');
    heading.textContent = card.title || label[card.kind];
    const handle = button('连线','拖到另一张卡片以连线'); handle.className = 'board-link-handle';
    const remove = button('×','删除卡片');
    const body = document.createElement('div'); body.className = 'board-card-content';
    const resize = button('','拖动调整卡片大小'); resize.className = 'board-resize';
    header.append(heading);
    if (card.source) {
      const source = button('原文','回到原文');
      source.onclick = async () => {
        if (busy) return;
        try { await follow(card.source!); } catch (e) { notice(message(e)); }
      };
      header.append(source);
    }
    header.append(handle, remove); article.append(header, body, resize);
    remove.onclick = () => {
      if (busy) return;
      board.cards = board.cards.filter(item => item !== card);
      board.edges = board.edges.filter(edge => edge.from !== card.id && edge.to !== card.id);
      article.remove(); drawEdges(); void save();
    };
    function content() {
      body.replaceChildren();
      if (card.imageAsset) {
        const image = document.createElement('img');
        image.alt = card.title || '粘贴的图片';
        body.append(image);
        void api.readBoardImage(board.bookId, card.imageAsset).then(url => { image.src = url; })
          .catch(e => { body.textContent = '读取图片失败。' + message(e); });
      }
      if (card.markdown || !card.imageAsset) {
        const text = document.createElement('div');
        renderMarkdown(text, card.markdown, href => {
          try { void follow(citationCommand(href)).catch(e => notice(message(e))); } catch (e) { notice(message(e)); }
        }, card.kind === 'ai' ? card.citations ?? [] : undefined);
        body.append(text);
      }
    }
    content();
    body.ondblclick = e => {
      if (busy || (e.target as HTMLElement).closest('button,a,textarea')) return;
      e.stopPropagation();
      const editor = document.createElement('textarea'); editor.className = 'board-editor';
      editor.setAttribute('aria-label','编辑卡片内容'); editor.placeholder = '输入 Markdown 或 LaTeX 公式…';
      editor.value = card.markdown;
      const original = card.markdown;
      const edit = () => { card.markdown = editor.value; card.updatedAt = Date.now(); void save(board); };
      editor.oninput = edit;
      editor.onblur = () => { editor.replaceWith(body); content(); };
      editor.onkeydown = event => {
        if (event.key === 'Escape') { editor.value = original; edit(); editor.blur(); }
        if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); editor.blur(); }
      };
      body.replaceWith(editor); editor.focus();
    };
    function moveOrResize(event: PointerEvent, resizing: boolean) {
      if (busy || event.button !== 0 || space) return;
      const original = { ...card }, scale = board.viewport.scale;
      drag(event, (dx,dy) => {
        if (resizing) { card.w = Math.max(175, original.w + dx / scale); card.h = Math.max(90, original.h + dy / scale); }
        else { card.x = original.x + dx / scale; card.y = original.y + dy / scale; }
        position(article, card); drawEdges();
      }, () => { card.updatedAt = Date.now(); void save(board); });
    }
    header.onpointerdown = event => { if (!(event.target as HTMLElement).closest('button')) moveOrResize(event, false); };
    resize.onpointerdown = event => moveOrResize(event, true);
    handle.onpointerdown = event => {
      if (busy || event.button !== 0 || space) return;
      const preview = document.createElementNS('http://www.w3.org/2000/svg','path');
      preview.classList.add('board-edge','preview'); edges.append(preview);
      drag(event, (_dx,_dy,e) => preview.setAttribute('d',curve({ x: card.x + card.w, y: card.y + card.h / 2 },
        worldPoint(board.viewport, margin(), screenPoint(e.clientX, e.clientY)))), (e,cancelled) => {
        preview.remove();
        const other = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('.board-card')?.dataset.cardId;
        if (!cancelled && other && other !== card.id && !board.edges.some(edge => edge.from === card.id && edge.to === other)) {
          board.edges.push({ id: 'e-' + crypto.randomUUID(), from: card.id, to: other, label: '' });
          drawEdges(); void save(board);
        }
      });
    };
    cards.append(article);
    return body;
  }
  function render() {
    cards.replaceChildren();
    for (const card of active?.cards ?? []) renderCard(card);
    drawEdges(); layout(); availability();
  }
  async function bind(bookId: string, unitId: string, reload = false) {
    if (!reload && target?.bookId === bookId && target.unitId === unitId) return loading;
    const token = ++version;
    target = { bookId, unitId }; active = undefined; lastPointer = undefined; render(); notice('');
    loading = (async () => {
      await persistence.waitForUnit(bookId,unitId);
      if (token !== version) return;
      const draft = persistence.draft(bookId,unitId);
      try {
        const board = draft ?? await api.loadBoard(bookId,unitId);
        if (token !== version) return;
        active = board; render();
        if (draft) notice('此节有尚未保存的改动。', () => { notice(''); void save(board); });
      } catch (e) {
        if (token === version) notice('读取白板失败。' + message(e), () => { void bind(bookId, unitId, true); });
      }
    })();
    return loading;
  }
  function leave() {
    version++; active = target = undefined; frame.style.removeProperty('height'); render(); notice('');
  }
  function zoom(point: Point, scale: number) {
    if (!active || busy) return;
    active.viewport = zoomAt(active.viewport, margin(), point, scale); layout(); void save();
  }
  function gesture(data: BoardGesture) {
    if (!active || busy || ![data.x,data.y,data.dx,data.dy].every(Number.isFinite)) return;
    if (data.kind === 'pan') {
      active.viewport.x += data.dx; active.viewport.y += data.dy; layout(); void save();
    } else if (data.kind === 'zoom') {
      const box = frame.getBoundingClientRect();
      lastPointer = screenPoint(box.left + data.x * box.width, box.top + data.y * box.height);
      zoom(lastPointer,active.viewport.scale * Math.exp(-data.dy * .002));
    }
  }
  function setHand(value: boolean) {
    hand = value;
    id('board-select').setAttribute('aria-pressed', String(!hand));
    id('board-hand').setAttribute('aria-pressed', String(hand));
    viewport.classList.toggle('can-pan', space || hand);
    layout();
  }
  id('board-select').onclick = () => setHand(false);
  id('board-hand').onclick = () => setHand(true);
  viewport.addEventListener('pointermove', e => { lastPointer = screenPoint(e.clientX, e.clientY); });
  id('board-zoom-in').onclick = () => zoom(lastPointer ?? center(), (active?.viewport.scale ?? 1) * 1.2);
  id('board-zoom-out').onclick = () => zoom(lastPointer ?? center(), (active?.viewport.scale ?? 1) / 1.2);
  id('board-scale').onclick = () => zoom(lastPointer ?? center(), 1);
  id('board-center').onclick = () => { if (active) { active.viewport = home(); layout(); void save(); } };
  viewport.addEventListener('wheel', e => {
    if (!active || busy) return;
    const factor = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? viewport.clientHeight : 1;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault(); zoom(screenPoint(e.clientX, e.clientY), active.viewport.scale * Math.exp(-e.deltaY * factor * .002));
    } else if (!(e.target as Element).closest('.board-card')) {
      e.preventDefault(); active.viewport.x -= e.deltaX * factor; active.viewport.y -= e.deltaY * factor; layout(); void save();
    }
  }, { passive: false });
  window.addEventListener('keydown', e => {
    if (e.code !== 'Space' || !active || document.querySelector('dialog[open]') ||
        (e.target instanceof Element && e.target.closest('input,textarea,button,select,[contenteditable]'))) return;
    space = true; viewport.classList.add('can-pan'); layout(); e.preventDefault();
  });
  const releaseSpace = () => { if (space) { space = false; viewport.classList.toggle('can-pan', hand); layout(); } };
  window.addEventListener('keyup', e => { if (e.code === 'Space') releaseSpace(); });
  window.addEventListener('blur', releaseSpace);
  viewport.addEventListener('pointerdown', event => {
    if (busy || !active || (event.button !== 1 && (event.button !== 0 ||
        (!space && !hand && (event.target as Element).closest('.board-card,.board-edge'))))) return;
    viewport.focus({ preventScroll: true });
    const view = active.viewport, start = { x: view.x, y: view.y };
    drag(event, (dx,dy) => { view.x = start.x + dx; view.y = start.y + dy; layout(); }, () => {
      if (view.x !== start.x || view.y !== start.y) void save();
    });
  }, {capture: true});

  // Choose a visible part of the canvas, including when the companion floats over its right side.
  function availableArea() {
    const area = viewport.getBoundingClientRect();
    const overlay = document.querySelector('#chat-panel:not([hidden]):not(.full)')?.getBoundingClientRect();
    if (!overlay || overlay.left >= area.right || overlay.right <= area.left ||
        overlay.top >= area.bottom || overlay.bottom <= area.top) return area;
    const candidates = [
      new DOMRect(area.left, area.top, Math.max(0, overlay.left - area.left), area.height),
      new DOMRect(overlay.right, area.top, Math.max(0, area.right - overlay.right), area.height),
      new DOMRect(area.left, area.top, area.width, Math.max(0, overlay.top - area.top)),
      new DOMRect(area.left, overlay.bottom, area.width, Math.max(0, area.bottom - overlay.bottom))
    ];
    return candidates.sort((a,b) => b.width * b.height - a.width * a.height)[0];
  }
  function rightOfPaper(board: Board, height: number, paperY?: number) {
    const area = availableArea();
    const scale = board.viewport.scale;
    const visible = worldPoint(board.viewport, margin(), screenPoint(area.left + 20, area.top + 26));
    const x = paperY === undefined ? Math.max(frame.offsetWidth + 28, visible.x) : frame.offsetWidth + 28;
    let y = paperY ?? visible.y;
    const column = board.cards.filter(c => c.x < x + 320 + 12 && c.x + c.w + 12 > x).sort((a,b) => a.y - b.y);
    for (const card of column) {
      if (y + height + 14 <= card.y) break;
      if (y < card.y + card.h + 14) y = card.y + card.h + 14;
    }
    // Fill the next visible column before panning away from the user's current paragraph.
    if (paperY === undefined && y > visible.y && (y - visible.y + height) * scale > area.height - 48) {
      const far = area.width / scale + visible.x;
      const nextX = Math.max(x + 344, ...column.map(c => c.x + c.w + 24));
      if (nextX + 320 < far && !board.cards.some(c => c.x < nextX + 320 && c.x + c.w > nextX && c.y < visible.y + height && c.y + c.h > visible.y))
        return {x: nextX, y: visible.y};
    }
    return {x, y};
  }
  function addCard(kind: Card['kind'], markdown: string, options: { source?: Source; citations?: string[]; point?: Point; paperY?: number } = {}) {
    if (!active || busy) throw Error('请先打开当前节的白板。');
    const board = active;
    const point = options.point ?? {x:0, y:0};
    const now = Date.now();
    const card: Card = { id: 'c-' + crypto.randomUUID(), kind, ...point, w: 320, h: 200, title: label[kind],
      markdown, createdAt: now, updatedAt: now };
    if (options.source) card.source = options.source;
    if (options.citations) card.citations = options.citations;
    const body = renderCard(card), article = body.parentElement!;
    if (markdown) {
      article.style.height = 'auto';
      body.style.flex = 'none';
      const maxHeight = Math.max(200, Math.min(720, (availableArea().height - 32) / board.viewport.scale));
      card.h = Math.max(84, Math.min(article.offsetHeight + 2, maxHeight));
      body.style.removeProperty('flex');
    }
    if (!options.point) Object.assign(card, rightOfPaper(board, card.h, options.paperY));
    position(article, card);
    board.cards.push(card);
    reveal(board,card); void save();
    return body;
  }
  function reveal(board:Board, card:Card) {
    const area = availableArea(), corner = screenPoint(area.left,area.top);
    const docked = document.querySelector('#chat-panel.full:not([hidden])');
    if (docked && card.kind === 'ai' && card.x >= frame.offsetWidth) {
      const view = board.viewport, span = card.x + card.w;
      const scale = Math.min(view.scale, Math.max(.35, (area.width - margin() - 14) / span));
      if (scale < view.scale) {
        const anchor = {x:margin() + view.x, y:0};
        board.viewport = zoomAt(view, margin(), anchor, scale);
        board.viewport.x = 0;
      }
    }
    const v = board.viewport;
    const left = margin() + v.x + card.x * v.scale - corner.x, top = v.y + card.y * v.scale - corner.y;
    const fit = (start: number, length: number, limit: number) =>
      Math.max(12, Math.min(start, limit - Math.min(length, limit) - 12)) - start;
    v.x += fit(left, card.w * v.scale, area.width);
    v.y += fit(top, card.h * v.scale, area.height);
    layout();
  }
  function note(point?: Point) {
    if (!active || busy) return;
    addCard('note','',{point}).dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));
  }
  id('board-note').onclick = () => note();
  viewport.ondblclick = event => {
    if (active && !(event.target as Element).closest('.board-card,.board-edge')) note(worldPoint(active.viewport, margin(), screenPoint(event.clientX, event.clientY)));
  };
  async function paste(text: string, image?: Blob) {
    if (!active || busy || (!text && !image)) return;
    const board = active;
    const point = rightOfPaper(board, 200);
    try {
      if (!image) { addCard('note',text); return; }
      await persistence.pasteImage(board,point,async () => {
        if (image.size > 16 * 1024 * 1024) throw Error('请选择 16 MiB 以内的图片。');
        let png: Blob = image;
        if (image.type !== 'image/png') {
          const bitmap = await createImageBitmap(image);
          try {
            if (bitmap.width * bitmap.height > 24000000) throw Error('图片尺寸过大。');
            const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
            canvas.getContext('2d')!.drawImage(bitmap, 0, 0); png = await canvas.convertToBlob({ type: 'image/png' });
          } finally { bitmap.close(); }
        }
        return api.saveBoardImage(board.bookId, new Uint8Array(await png.arrayBuffer()));
      },card=>{
        if (active === board) { renderCard(card); reveal(board,card); }
      });
    } catch (e) { notice('粘贴到 ' + board.unitId + ' 失败。' + message(e)); }
  }
  window.addEventListener('paste', event => {
    if (!active || busy || document.querySelector('dialog[open]') ||
        (event.target as Element)?.closest?.('textarea,input,select,[contenteditable]:not([contenteditable=false])')) return;
    const data = event.clipboardData;
    if (!data) return;
    const image = [...data.items].find(item => item.type.startsWith('image/'))?.getAsFile();
    const text = data.getData('text/plain');
    if (!image && !text) return;
    event.preventDefault();
    void paste(text, image ?? undefined);
  });

  async function backup(importing: boolean) {
    if (!target || busy) return;
    const selected = target;
    if (importing && !window.confirm('导入备份会替换这本教材的全部白板和图片。继续导入？')) return;
    busy = true; availability();
    id<HTMLDetailsElement>('board-backup').open = false;
    try {
      await persistence.flush(selected.bookId);
      if (importing) {
        if (await api.importBoards(selected.bookId) && target?.bookId === selected.bookId) await bind(target.bookId,target.unitId,true);
      } else if (await api.exportBoards(selected.bookId)) notice('白板备份已导出。');
    } catch (e) { notice(message(e)); }
    finally { busy = false; availability(); }
  }
  id('board-export').onclick = () => void backup(false);
  id('board-import').onclick = () => void backup(true);
  availability();
  return { bind, leave, gesture, paste,
    setPaperHeight(height: number) {
      if (Number.isFinite(height) && height > 0 && frame.offsetHeight !== height) frame.style.height = height + 'px';
      layout();
    },
    async revealPaper(unitId: string, y: number) {
      const current = target;
      await loading;
      if (target !== current || active?.unitId !== unitId || !Number.isFinite(y)) return;
      active.viewport.x = 0;
      active.viewport.y = Math.min(0, viewport.clientHeight * .24 - paperTop - y * active.viewport.scale);
      layout(); void save();
    },
    flush:()=>persistence.flush(),
    async excerpt(source: Source, markdown = source.quote, placement: ExcerptPlacement = {}) {
      const selected = target;
      await loading;
      if (target !== selected || source.unitId !== active?.unitId) throw Error('阅读位置已切换，请重新选择原文。');
      const drop = placement.clientPoint;
      const point = drop ? worldPoint(active.viewport, margin(), screenPoint(drop.x, drop.y)) : undefined;
      addCard('excerpt', markdown, {source, point, paperY: placement.paperY});
    },
    addAI: (markdown: string, citations: string[]) => { addCard('ai', markdown, {citations}); }
  };
}
