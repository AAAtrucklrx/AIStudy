interface Size { width: number; height: number }
interface Box extends Size { left: number; top: number }
type Edge = 'n' | 's' | 'w' | 'e' | 'se';
const minWidth = 300, minHeight = 300;
const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

export function fitBox(box: Box, view: Size): Box {
  const width = clamp(box.width, minWidth, view.width), height = clamp(box.height, minHeight, view.height);
  return { left: clamp(box.left, 0, view.width - width), top: clamp(box.top, 0, view.height - height), width, height };
}

export function resizeBox(start: Box, edge: Edge, dx: number, dy: number, view: Size): Box {
  const box = fitBox(start, view);
  const right = box.left + box.width, bottom = box.top + box.height;
  if (edge === 'w') {
    box.left = clamp(box.left + dx, 0, right - Math.min(minWidth, view.width));
    box.width = right - box.left;
  } else if (edge.includes('e')) box.width = clamp(box.width + dx, minWidth, view.width - box.left);
  if (edge === 'n') {
    box.top = clamp(box.top + dy, 0, bottom - Math.min(minHeight, view.height));
    box.height = bottom - box.top;
  } else if (edge.includes('s')) box.height = clamp(box.height + dy, minHeight, view.height - box.top);
  return box;
}

export const dockWidth = (requested: number, viewportWidth: number) => clamp(requested, 300, viewportWidth * .65);
const storageKey = 'aifs:chat-layout:v1';

export function initChatLayout(panel: HTMLElement, divider: HTMLElement) {
  const header = panel.querySelector<HTMLElement>('.chat-header')!;
  let preferred: Box | undefined, preferredDock = 382;
  let docked = false;
  try {
    const data = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (Number.isFinite(data?.dockWidth)) preferredDock = data.dockWidth;
    const box = data?.floating;
    if (box && [box.left, box.top, box.width, box.height].every(Number.isFinite)) preferred = box;
  } catch { /* A fresh layout also works without local storage. */ }
  function remember() {
    try { localStorage.setItem(storageKey, JSON.stringify({ floating: preferred, dockWidth: preferredDock })); }
    catch { /* Keep using the chosen layout for this window. */ }
  }
  const view = () => ({ width: window.innerWidth, height: window.innerHeight });
  function box() {
    const bounds = view(), width = Math.min(440, bounds.width - 24), height = Math.min(540, bounds.height - 36);
    return fitBox(preferred ?? { width, height, left: bounds.width - width - 20, top: bounds.height - height - 18 }, bounds);
  }
  function paint() {
    const rect = box();
    panel.style.setProperty('--float-x', rect.left + 'px'); panel.style.setProperty('--float-y', rect.top + 'px');
    panel.style.setProperty('--float-width', rect.width + 'px'); panel.style.setProperty('--float-height', rect.height + 'px');
    const w = dockWidth(preferredDock, innerWidth);
    panel.style.setProperty('--chat-width', w + 'px');
    divider.setAttribute('aria-valuemin', String(Math.round(dockWidth(0,innerWidth))));
    divider.setAttribute('aria-valuemax', String(Math.round(innerWidth * .65)));
    divider.setAttribute('aria-valuenow', String(Math.round(w)));
  }
  window.addEventListener('resize', paint);

  function pointerDrag(event: PointerEvent, move: (dx: number, dy: number) => void) {
    if (event.button !== 0 || !event.isPrimary) return;
    const handle = event.currentTarget as HTMLElement, events = new AbortController();
    const startX = event.clientX, startY = event.clientY;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add('moving-chat');
    handle.addEventListener('pointermove', e => {
      if (e.pointerId !== event.pointerId) return;
      move(e.clientX - startX, e.clientY - startY); paint();
    }, { signal: events.signal });
    const finish = (e: PointerEvent) => {
      if (e.pointerId !== event.pointerId) return;
      events.abort();
      document.body.classList.remove('moving-chat');
      if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
      remember();
    };
    for (const name of ['pointerup','pointercancel','lostpointercapture'] as const) handle.addEventListener(name, finish, { signal: events.signal });
  }
  function keyboard(event: KeyboardEvent, move: (dx: number, dy: number) => void) {
    if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)) return;
    const step = event.shiftKey ? 1 : 16;
    const dx = event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0;
    const dy = event.key === 'ArrowUp' ? -step : event.key === 'ArrowDown' ? step : 0;
    event.preventDefault(); move(dx, dy); paint(); remember();
  }
  function moveBox(start: Box, dx: number, dy: number) {
    preferred = fitBox({ ...start, left: start.left + dx, top: start.top + dy }, view());
  }
  header.onpointerdown = e => {
    if (docked || (e.target as Element).closest('button,select,input,a')) return;
    const start = box();
    pointerDrag(e, (dx,dy) => moveBox(start, dx, dy));
  };
  header.onkeydown = e => { if (!docked && e.target === header) keyboard(e, (dx,dy) => moveBox(box(), dx, dy)); };
  for (const [edge, title] of Object.entries({ n:'上边', s:'下边', w:'左边', e:'右边', se:'右下角' }) as [Edge,string][]) {
    const handle = document.createElement('button');
    handle.type = 'button';
    handle.className = 'chat-resize'; handle.dataset.edge = edge;
    handle.title = '拖动' + title + '调整悬浮窗大小，也可使用方向键';
    handle.setAttribute('aria-label', handle.title);
    handle.onpointerdown = e => {
      const start = box();
      pointerDrag(e, (dx,dy) => { preferred = resizeBox(start, edge, dx, dy, view()); });
    };
    handle.onkeydown = e => keyboard(e, (dx,dy) => { preferred = resizeBox(box(), edge, dx, dy, view()); });
    panel.append(handle);
  }
  divider.onpointerdown = e => {
    const initial = dockWidth(preferredDock,innerWidth);
    pointerDrag(e, dx => { preferredDock = dockWidth(initial - dx, innerWidth); });
  };
  divider.onkeydown = e => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') keyboard(e, dx => { preferredDock = dockWidth(dockWidth(preferredDock,innerWidth) - dx,innerWidth); });
  };
  paint();
  return {
    setDocked(value: boolean) {
      docked = value;
      panel.classList.toggle('full', value);
      header.tabIndex = value ? -1 : 0;
      header.title = value ? '' : '拖动标题栏或使用方向键移动悬浮窗';
      paint();
    }
  };
}
