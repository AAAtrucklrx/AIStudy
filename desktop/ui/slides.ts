type Deck = { id: string; name: string; kind: 'pptx' | 'pdf'; pages: number };
type Page = { uploadId: string; page: number; title: string; text: string; notes: string; images: string[]; imageOnly: boolean };
export type SlideRef = { uploadId: string; page: number };
export interface SlidesAPI {
  importSlides(bookId: string): Promise<Deck | null>;
  listSlides(bookId: string): Promise<Deck[]>;
  pagePreview(bookId: string, uploadId: string, page: number): Promise<Page>;
  settings(): Promise<{ visionModel: string }>;
}
const byId = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const errorText = (e: unknown) => e instanceof Error ? e.message : String(e);

export function initSlides(api: SlidesAPI, full: () => void, send: (prompt: string) => void, report: (text: string) => void) {
  const panel = byId('slides-panel'), pageView = byId('slide-page'), status = byId('slide-status');
  const deckSelect = byId<HTMLSelectElement>('slide-deck'), number = byId<HTMLInputElement>('slide-number');
  const prev = byId<HTMLButtonElement>('prev-slide'), next = byId<HTMLButtonElement>('next-slide');
  const upload = byId<HTMLButtonElement>('upload-slides');
  const compare = byId<HTMLButtonElement>('compare-slide'), derive = byId<HTMLButtonElement>('derive-slide');
  let bookId = '', decks: Deck[] = [], deck: Deck | undefined, current: Page | null = null;
  const chip = byId<HTMLButtonElement>('slide-chip');
  let attach = false;
  let generation = 0, libraryRead = 0, fullMode = false, querying = false;
  function showStatus(text: string) { status.textContent = text; status.hidden = !text; }
  function visible() { panel.hidden = !(fullMode && decks.length); }
  function chipState() {
    chip.hidden = !fullMode || !current;
    chip.textContent = current ? (attach ? '课件第 ' + current.page + ' 页 ×' : '＋ 附上课件第 ' + current.page + ' 页') : '';
    chip.setAttribute('aria-pressed', String(attach));
  }
  chip.onclick = () => { attach = !attach; chipState(); };
  function buttons() {
    chipState();
    const page = current?.page ?? Number(number.value);
    prev.disabled = !deck || page <= 1;
    next.disabled = !deck || page >= deck.pages;
    derive.disabled = compare.disabled = !current || querying;
  }
  function renderPage(data: Page, selected: Deck) {
    const nodes: Node[] = [];
    const copy = (tag: 'h3' | 'p' | 'h4', value: string) => {
      if (!value) return;
      const node = document.createElement(tag); node.textContent = value; nodes.push(node);
    };
    pageView.className = selected.kind;
    if (selected.kind === 'pptx') {
      copy('h3', data.title || '幻灯片 ' + data.page);
      if (data.text !== data.title) copy('p', data.text);
    }
    for (const [i, src] of data.images.entries()) {
      if (!src.startsWith('data:image/')) continue;
      const image = document.createElement('img'); image.src = src;
      image.alt = selected.kind === 'pdf' ? selected.name + ' 第 ' + data.page + ' 页' : '本页插图 ' + (i + 1);
      nodes.push(image);
    }
    if (data.notes) { copy('h4', '演讲者备注'); copy('p', data.notes); }
    pageView.replaceChildren(...nodes);
    byId('slide-scroll').scrollTop = 0;
  }
  async function warning() {
    const data = current;
    if (!data) return;
    const settings = data.imageOnly ? await api.settings() : null;
    if (data === current) showStatus(data.imageOnly && !settings?.visionModel ?
      '该页以图片为主，请在设置中选择支持视觉的模型或导出可复制文字版 PDF。' : '');
  }
  async function showPage(id: string, page: number) {
    const selected = decks.find(item => item.id === id);
    if (!selected) throw Error('当前教材中找不到引用的课件。');
    if (!Number.isInteger(page) || page < 1 || page > selected.pages) throw Error('请输入 1 到 ' + selected.pages + ' 之间的页码。');
    const requested = ++generation;
    current = null; attach = false; deck = selected;
    deckSelect.value = id; number.max = String(selected.pages); number.value = String(page);
    byId('slide-total').textContent = '/ ' + selected.pages;
    pageView.replaceChildren(); showStatus('正在读取第 ' + page + ' 页…'); buttons();
    try {
      const data = await api.pagePreview(bookId, id, page);
      if (requested !== generation) throw Error('已切换到其他课件页面。');
      if (data.page !== page || data.uploadId !== id) throw Error('课件页与请求不匹配。');
      current = data; renderPage(data, selected); buttons(); await warning();
    } catch (e) {
      if (requested === generation) showStatus(errorText(e));
      throw e;
    }
  }
  const manualPage = (id: string, page: number) => { void showPage(id, page).catch(e => {
    if (deck?.id === id && Number(number.value) === page) {
      if (current) number.value = String(current.page);
      showStatus(errorText(e));
    }
  }); };
  function menu() {
    deckSelect.replaceChildren(...decks.map(item => new Option(item.name, item.id)));
    visible(); buttons();
  }
  async function load(book: string) {
    if (book === bookId) return;
    const sequence = ++libraryRead;
    generation++; attach = false; bookId = book; decks = []; deck = undefined; current = null;
    pageView.replaceChildren(); showStatus(''); menu();
    if (!book) return;
    try {
      const found = await api.listSlides(book);
      if (sequence !== libraryRead) return;
      decks = found; menu();
      if (fullMode && decks.length) manualPage(decks[0].id, 1);
    } catch (e) { if (sequence === libraryRead) report(errorText(e)); }
  }
  upload.onclick = async () => {
    const targetBook = bookId;
    if (!targetBook) return;
    upload.disabled = true;
    try {
      const imported = await api.importSlides(targetBook);
      if (!imported || targetBook !== bookId) return;
      const sequence = ++libraryRead;
      const found = await api.listSlides(targetBook);
      if (sequence !== libraryRead) return;
      decks = found; menu();
      deck = imported; full();
      await showPage(imported.id, 1);
    } catch (e) { if (targetBook === bookId) { full(); report(errorText(e)); } }
    finally { upload.disabled = false; }
  };
  prev.onclick = () => { if (deck) manualPage(deck.id, Number(number.value) - 1); };
  next.onclick = () => { if (deck) manualPage(deck.id, Number(number.value) + 1); };
  number.onchange = () => {
    if (!deck) return;
    const requested = number.valueAsNumber;
    if (!Number.isInteger(requested) || requested < 1 || requested > deck.pages) {
      number.value = String(current?.page ?? 1);
      showStatus('请输入 1 到 ' + deck.pages + ' 之间的页码。');
      return;
    }
    manualPage(deck.id, requested);
  };
  number.onkeydown = event => { if (event.key === 'Enter') number.blur(); };
  deckSelect.onchange = () => manualPage(deckSelect.value, 1);
  for (const button of [compare, derive]) button.onclick = () => {
    attach = true; chipState(); send(button.textContent!);
  };
  return {
    load,
    state() { return fullMode && attach && current ? { uploadId: current.uploadId, page: current.page } : undefined; },
    mode(value: boolean) {
      fullMode = value; if (!value) attach = false; visible(); chipState();
      if (value && decks.length && !deck) manualPage(decks[0].id, 1);
    },
    setBusy(value: boolean) { querying = value; buttons(); },
    async jump(page: number, uploadId?: string) {
      const id = uploadId || deck?.id || decks[0]?.id;
      if (!id) throw Error('请先打开引用的课件。');
      full();
      await showPage(id, page);
    },
    warning
  };
}
