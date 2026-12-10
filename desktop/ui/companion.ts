import { citationCommand, type Command } from './citation.js';
export { citationCommand, type Command } from './citation.js';
import { renderMarkdown } from './markdown.js';
import { initSessions, type SessionsAPI } from './sessions.js';
import { initChatLayout } from './chat-layout.js';
import { initBoard, type BoardAPI } from './board.js';
import { initSelection, type SelectionAPI } from './selection.js';
import { initSlides, type SlidesAPI, type SlideRef } from './slides.js';

type Provider = 'deepseek' | 'dashscope' | 'siliconflow' | 'custom';
type ModelFields = { baseURL: string; model: string; visionModel: string };
type Settings = ModelFields & { hasKey: boolean; provider: Provider; presets: Record<Exclude<Provider, 'custom'>, ModelFields> };
type ModelForm = Partial<ModelFields> & { provider: Provider; apiKey?: string };
type ReaderContext = { unitId: string; title: string; blocks: { id: string; text: string }[]; selection: string; selectionBlockId: string; concept: string; videoTime: number | null };

type History = { role: 'user' | 'assistant'; content: string };
type Reader = { bookId: string; version: string; entry: string; entryPath: string; origin: string; goToEntry(key: string): void };
type CatalogBook = { id: string; title: string; version: string; archive?: unknown; chapters: { id: string; title: string }[] };
export interface CompanionAPI extends SlidesAPI, BoardAPI, SelectionAPI, SessionsAPI {
  onPrepareClose(prepare:()=>Promise<void>, resume:()=>void):Promise<void>;
  settings(): Promise<Settings>;
  saveSettings(value: ModelForm): Promise<unknown>;
  testConnection(value: ModelForm): Promise<{ ok: boolean; message: string; latencyMs?: number }>;
  catalog(): Promise<{ books: CatalogBook[]; updates?: string[] }>;
  download(bookId: string, entry?: string): Promise<unknown>;
  chat(request: { bookId: string; version: string; entry: string; history: History[]; context: ReaderContext | null; slide?: SlideRef; withCitations: true }): Promise<{content:string; citations:string[]}>;
  cancel(): Promise<unknown>;
  onTool(cb: (tool: string) => void): void;
  onText(cb: (text: string) => void): void;
  onControl(cb: (request: { requestId: string; command: Command }) => void): void;
  controlResult(requestId: string, ok: boolean, error?: string): void;
}
declare global {
  interface Window {
    katex: { renderToString(tex: string, options: Record<string, unknown>): string; render(latex: string, element: HTMLElement, options: { throwOnError: boolean; displayMode: boolean; trust: boolean }): void };
  }
}
const el = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const messageOf = (e: unknown) => e instanceof Error ? e.message : String(e);
function chatIcon(name: string) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg'), use = document.createElementNS(ns, 'use');
  svg.setAttribute('class', 'chat-icon');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '#icon-' + name);
  svg.append(use);
  return svg;
}
function announce(node: HTMLElement, text: string) {
  node.textContent = text;
  node.hidden = !text;
}
function clip(value: unknown, limit: number) { return typeof value === 'string' ? value.slice(0, limit) : ''; }
function readContext(raw: Partial<ReaderContext>): ReaderContext {
  return {
    unitId: clip(raw.unitId, 200), title: clip(raw.title, 200),
    blocks: (Array.isArray(raw.blocks) ? raw.blocks.slice(0, 2) : []).map(b => ({ id: clip(b?.id, 200), text: clip(b?.text, 750) })),
    selection: clip(raw.selection, 800), selectionBlockId: clip(raw.selectionBlockId, 150), concept: clip(raw.concept, 200),
    videoTime: typeof raw.videoTime === 'number' && Number.isFinite(raw.videoTime) ? raw.videoTime : null
  };
}
export function initCompanion(api: CompanionAPI, refreshShelf: () => Promise<void>, checkBookUpdates: (known?: string[]) => Promise<void>) {
  const frame = el<HTMLIFrameElement>('reader-host'), panel = el('chat-panel'), divider = el('panel-divider');
  const pet = el<HTMLButtonElement>('pet'), dock = el('pet-dock'), ask = el<HTMLButtonElement>('ask-selection');
  const chip = el<HTMLButtonElement>('context-chip'), question = el<HTMLTextAreaElement>('question'), feed = el('messages');
  const guide = el<HTMLButtonElement>('key-guide'), chatStatus = el('chat-status');
  const send = el<HTMLButtonElement>('send-chat'), stop = el<HTMLButtonElement>('stop-chat');
  const expand = el<HTMLButtonElement>('expand-chat');
  const settingsDialog = el<HTMLDialogElement>('settings-dialog'), settingsForm = el<HTMLFormElement>('settings-form');
  const catalogDialog = el<HTMLDialogElement>('catalog-dialog'), catalogList = el('catalog-items'), catalogStatus = el('catalog-status');
  let reader: Reader | null = null, context: ReaderContext | null = null, includeContext = true;
  let pinnedSelection: ReaderContext | null = null;
  let mode: 'pet' | 'mini' | 'full' = 'pet';
  let sessionUnit = '';
  let toolNavigated = false;
  let statusTimer = 0;
  let running: { node: HTMLElement; answer: string; tools: string[] } | null = null;
  let control: { id: string; command: Command; waiting: boolean; done(): void; fail(e: Error): void } | null = null;

  const board = initBoard(api, follow, view => {
    if (reader) frame.contentWindow?.postMessage({type:'paper-viewport', ...view}, reader.origin);
  });
  void api.onPrepareClose(async () => {
    document.body.inert = true;
    await board.flush();
  }, () => { document.body.inert = false; }).catch(error => chatInfo(messageOf(error)));
  const selection = initSelection(api, board.excerpt);
  const slides = initSlides(api, () => setMode('full'), prompt => {
    question.value = prompt;
    void submit();
  }, chatInfo);

  const layout = initChatLayout(panel, divider);
  function setMode(next: typeof mode) {
    mode = next;
    slides.mode(next === 'full');
    panel.hidden = next === 'pet';
    layout.setDocked(next === 'full');
    divider.hidden = next !== 'full';
    dock.hidden = next !== 'pet';
    expand.querySelector('span')!.textContent = next === 'full' ? '自由悬浮' : '停靠右侧';
    expand.querySelector('use')!.setAttribute('href', next === 'full' ? '#icon-float' : '#icon-dock');
    if (next !== 'pet') question.focus();
  }
  function updateChip() {
    const attached = pinnedSelection || context;
    const title = attached?.title || attached?.unitId || '';
    const label = pinnedSelection?.selection ? '已选文字 · ' + title : title;
    chip.textContent = includeContext && label ? label + ' ×' : '＋ 附上阅读位置';
    chip.title = includeContext && label ? '移除' + label : '附上' + (label || '当前阅读上下文');
    chip.setAttribute('aria-pressed', String(Boolean(includeContext && title)));
    ask.hidden = !(pinnedSelection || context)?.selection;
  }
  function postControl() {
    if (!control || !reader || !frame.contentWindow) return;
    control.waiting = false;
    frame.contentWindow.postMessage({ type: 'reader-control', requestId: control.id, command: control.command }, reader.origin);
  }
  async function follow(command: Command) {
    if (!reader) throw new Error('请先打开一本教材。');
    if (command.slidePage) return slides.jump(command.slidePage, command.uploadId);
    if (!command.unitId && !command.conceptId && !command.blockId) throw new Error('缺少教材定位目标。');
    if (control) control.fail(new Error('另一条定位指令已开始。'));
    return new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(() => control?.fail(new Error('阅读器未能确认定位，请重新打开章节。')), 9000);
      control = {
        id: crypto.randomUUID(), command, waiting: false,
        done() { clearTimeout(timer); control = null; resolve(); },
        fail(error) { clearTimeout(timer); control = null; reject(error); }
      };
      if (command.entry && command.entry !== reader!.entry) {
        control.waiting = true;
        try { reader!.goToEntry(command.entry); } catch (e) { control?.fail(new Error(messageOf(e))); }
      } else if (context) postControl();
      else control.waiting = true;
    });
  }
  window.addEventListener('message', event => {
    if (!reader || event.origin !== reader.origin || event.source !== frame.contentWindow || event.data?.entryPath !== reader.entryPath) return;
    if (event.data.type === 'reader-context' && event.data.context) {
      context = readContext(event.data.context);
      void board.bind(reader.bookId, context.unitId);
      selection.update(event.data.context);
      syncSessions();
      updateChip();
      if (control?.waiting) postControl();
    }
    if (event.data.type === 'paper-height') board.setPaperHeight(event.data.height);
    if (event.data.type === 'reader-reveal') {
      void board.bind(reader.bookId, event.data.unitId).then(() => board.revealPaper(event.data.unitId, event.data.y));
    }
    if (event.data.type === 'board-gesture') board.gesture(event.data.gesture);
    if (event.data.type === 'reader-drag-ended') selection.endReaderDrag(event.data);
    if (event.data.type === 'reader-block-copied') selection.blockCopied(event.data.ok === true);
    if (event.data.type === 'reader-block-action') selection.blockAction(event.data);
    if (event.data.type === 'reader-paste' && context && event.data.unitId === context.unitId) {
      const {text,image} = event.data;
      if (typeof text === 'string' && (!image || (image instanceof Blob && image.type.startsWith('image/')))) {
        void board.paste(text,image || undefined);
      }
    }
    if (event.data.type === 'reader-unit-text') selection.copied(event.data.text);
    if (event.data.type === 'reader-controlled' && control && event.data.requestId === control.id) {
      if (event.data.ok) control.done();
      else control.fail(new Error(clip(event.data.error, 500) || '阅读器无法定位该引用。'));
    }
  });
  api.onControl(async ({ requestId, command }) => {
    if (running && !command.slidePage) toolNavigated = true;
    try { await follow(command); api.controlResult(requestId, true); }
    catch (e) { api.controlResult(requestId, false, messageOf(e)); }
  });
  chip.onclick = () => { includeContext = !includeContext; updateChip(); };
  pet.onclick = () => setMode('mini');
  expand.onclick = () => setMode(mode === 'full' ? 'mini' : 'full');
  el('close-chat').onclick = () => { setMode('pet'); pet.focus(); };
  ask.onpointerdown = event => {
    if (context?.selection) pinnedSelection = context;
    event.preventDefault();
  };
  ask.onclick = () => {
    pinnedSelection ||= context?.selection ? context : null;
    includeContext = true;
    updateChip();
    question.value = '请解释我在教材中选中的这段内容。';
    setMode('mini');
  };

  let drag: { x: number; y: number; left: number; top: number; moved: boolean } | null = null;
  pet.onpointerdown = event => {
    if (event.button !== 0) return;
    const rect = dock.getBoundingClientRect();
    drag = { x: event.clientX, y: event.clientY, left: rect.left, top: rect.top, moved: false };
    pet.setPointerCapture(event.pointerId);
  };
  pet.onpointermove = event => {
    if (!drag) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    drag.moved = true;
    Object.assign(dock.style, { left: Math.max(0, Math.min(innerWidth - dock.offsetWidth, drag.left + dx)) + 'px',
      top: Math.max(0, Math.min(innerHeight - dock.offsetHeight, drag.top + dy)) + 'px', right: 'auto', bottom: 'auto' });
  };
  pet.onpointerup = () => {
    if (drag?.moved) pet.addEventListener('click', event => event.stopImmediatePropagation(), { capture: true, once: true });
    drag = null;
  };
  pet.onpointercancel = () => { drag = null; };
  function chatInfo(text: string, tone: 'info' | 'success' | 'error' = 'error') {
    clearTimeout(statusTimer);
    chatStatus.dataset.tone = tone;
    announce(chatStatus, text);
    if (text && tone === 'success') statusTimer = window.setTimeout(() => announce(chatStatus, ''), 2800);
  }
  function bubble(role: History['role'], content: string) {
    const item = document.createElement('div');
    item.className = 'bubble ' + role;
    if (role === 'user') item.textContent = content;
    else {
      const byline = document.createElement('div'), body = document.createElement('div');
      byline.className = 'answer-byline';
      byline.append(chatIcon('book'), '伴学助手');
      body.className = 'answer-body';
      item.append(byline, body);
    }
    feed.append(item);
    return item;
  }
  function showAnswer(node: HTMLElement, text: string, confirmed: boolean, citations: string[] = []) {
    const body = node.querySelector<HTMLElement>('.answer-body');
    if (!body) return;
    renderMarkdown(body, text, confirmed ? href => {
      try { void follow(citationCommand(href)).catch(e => chatInfo(messageOf(e))); }
      catch (e) { chatInfo(messageOf(e)); }
    } : undefined, citations);
    if (!confirmed) return;
    const actions = document.createElement('div');
    actions.className = 'reply-actions';
    const copy = document.createElement('button'), pin = document.createElement('button');
    copy.type = pin.type = 'button';
    copy.setAttribute('aria-label','复制内容'); copy.append(chatIcon('copy'), '复制');
    pin.append(chatIcon('board'), '贴到白板');
    copy.onclick = async () => {
      try { await api.copyText(text); chatInfo('已复制回答。', 'success'); } catch (e) { chatInfo(messageOf(e)); }
    };
    pin.onclick = () => {
      try { board.addAI(text, citations); chatInfo('回答已贴到本节白板。', 'success'); }
      catch (e) { chatInfo(messageOf(e)); }
    };
    actions.append(copy,pin); body.append(actions);
  }
  const sessions = initSessions(api, messages => {
    feed.replaceChildren(); chatInfo(''); guide.hidden = true;
    for (const {role,content,citations,tools} of messages) {
      const node = bubble(role, content);
      if (role === 'assistant') {
        if (Array.isArray(tools)) showTools(node, tools.filter(name => typeof name === 'string'));
        showAnswer(node, content, true, citations);
      }
    }
    feed.scrollTop = feed.scrollHeight;
  }, chatInfo);
  function syncSessions() {
    if (!reader || !context || sessionUnit === context.unitId || (running && toolNavigated)) return;
    if (running) stopTurn();
    if (sessionUnit) question.value = '';
    sessionUnit = context.unitId;
    pinnedSelection = null; chatInfo('');
    const unit = sessionUnit;
    send.disabled = true;
    void sessions.bind(reader.bookId, unit).catch(e => chatInfo(messageOf(e))).finally(() => {
      if (sessionUnit === unit && !running) send.disabled = false;
    });
  }
  function paint(confirmed = false, citations: string[] = []) {
    if (!running) return;
    const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 100;
    showAnswer(running.node, running.answer, confirmed, citations);
    if (nearBottom) feed.scrollTop = feed.scrollHeight;
  }
  const toolNames: Record<string, string> = {
    get_reader_context: '查看阅读位置', search_book_content: '检索教材', read_book_unit: '查阅教材原文',
    control_reader_ui: '定位教材', list_uploaded_slides: '查看课件列表', inspect_slide_page: '查阅课件页', jump_to_slide: '定位课件'
  };
  function showTools(node: HTMLElement, names: string[]) {
    if (!names.length) return;
    let trace = node.querySelector<HTMLDetailsElement>('.tool-trace');
    if (!trace) {
      trace = document.createElement('details');
      trace.className = 'tool-trace';
      trace.append(document.createElement('summary'), document.createElement('ol'));
      node.querySelector('.answer-byline')?.after(trace);
    }
    const label = (name: string) => Object.hasOwn(toolNames, name) ? toolNames[name] : '查阅资料';
    const summary = names.length === 1 ? label(names[0]) : names.length + ' 次工具调用';
    trace.querySelector('summary')!.replaceChildren(chatIcon('book'), summary);
    trace.querySelector('ol')!.replaceChildren(...names.map(name => {
      const row = document.createElement('li'), id = document.createElement('code');
      id.textContent = name; row.append(label(name), id);
      return row;
    }));
  }
  api.onTool(name => {
    if (!running || typeof name !== 'string') return;
    running.tools.push(name);
    showTools(running.node, running.tools);
    chatInfo('');
  });
  let paintFrame = 0;
  api.onText(text => {
    if (!running || typeof text !== 'string') return;
    if (!running.answer && text) chatInfo('正在回答…', 'info');
    running.answer += text;
    pet.dataset.mood = 'speaking';
    if (!paintFrame) paintFrame = requestAnimationFrame(() => { paintFrame = 0; paint(); });
  });
  function busy(value: boolean) {
    send.disabled = value;
    slides.setBusy(value);
    sessions.setBusy(value);
    stop.hidden = !value; send.hidden = value;
    pet.dataset.mood = value ? 'thinking' : 'idle';
    panel.dataset.busy = String(value);
  }
  async function submit() {
    const asked = question.value.trim(), active = reader;
    if (!asked || !active || send.disabled) return;
    if (!context || !sessions.ready()) {
      if (context) { sessionUnit = ''; syncSessions(); }
      chatInfo('正在读取本节对话，请稍后再发送。', 'info');
      return;
    }
    toolNavigated = false;
    busy(true);
    chatInfo('');
    const turn = { node: document.createElement('div'), answer: '', tools: [] as string[] };
    running = turn;
    try {
      const settings = await api.settings();
      if (running !== turn || reader?.bookId !== active.bookId) return;
      if (!settings.hasKey) {
        guide.hidden = false;
        chatInfo('填写 API Key 后即可向伴学助手提问。', 'info');
        return;
      }
      guide.hidden = true;
      const user = { role: 'user' as const, content: asked };
      const messages = [...sessions.messages(), user];
      bubble('user', asked);
      turn.node = bubble('assistant', '');
      question.value = '';
      chatInfo('正在思考…', 'info');
      const attached = includeContext ? (pinnedSelection || context) : null;
      pinnedSelection = null;
      updateChip();
      const {content:answer,citations} = await api.chat({withCitations:true, bookId: active.bookId, version: active.version, entry: active.entry,
        history: messages.map(({role, content}) => ({role, content})), context: attached, slide: slides.state() });
      if (running !== turn) return;
      if (!answer.trim()) throw new Error('模型未返回回答。');
      turn.answer = answer;
      paint(true,citations);
      cancelAnimationFrame(paintFrame); paintFrame = 0;
      try {
        await sessions.append([user, { role: 'assistant', content: answer, citations, ...(turn.tools.length ? { tools: turn.tools } : {}) }]);
        if (running === turn) chatInfo('');
      } catch (error) {
        if (running === turn) chatInfo('回答已生成，会话未能保存。' + messageOf(error));
      }
    } catch (e) {
      if (running === turn) {
        paint();
        if (!turn.answer) turn.node.remove();
        if (!question.value) question.value = asked;
        chatInfo(messageOf(e));
      }
    } finally {
      if (running === turn) { running = null; busy(false); syncSessions(); }
    }
  }
  el<HTMLFormElement>('chat-form').onsubmit = event => { event.preventDefault(); void submit(); };
  question.onkeydown = event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      if (!event.repeat) void submit();
    }
  };
  for (const prompt of el('chat-prompts').querySelectorAll('button')) {
    prompt.onclick = () => {
      question.value = prompt.textContent || '';
      question.focus();
      void submit();
    };
  }
  stop.onclick = () => { void api.cancel().catch(e => chatInfo(messageOf(e))); };
  function stopTurn() {
    if (running) void api.cancel().catch(e => chatInfo(messageOf(e)));
    running = null;
    busy(false);
    cancelAnimationFrame(paintFrame); paintFrame = 0;
  }
  function resetChat() {
    stopTurn();
    feed.replaceChildren();
    question.value = '';
    guide.hidden = true;
    includeContext = true; pinnedSelection = null;
    chatInfo('');
    setMode('pet');
  }

  const input = (key: string) => settingsForm.elements.namedItem(key) as HTMLInputElement;
  const provider = settingsForm.elements.namedItem('provider') as HTMLSelectElement;
  const modelFields = el<HTMLFieldSetElement>('model-fields'), customFields = el<HTMLFieldSetElement>('custom-model-fields');
  const settingsStatus = el('settings-status'), testButton = el<HTMLButtonElement>('test-connection');
  const saveButton = settingsForm.querySelector<HTMLButtonElement>('[type=submit]')!;
  let saved: Settings | undefined, settingsRevision = 0;
  const modelKeys = ['baseURL', 'model', 'visionModel'] as const;
  function lockSettings(busy: boolean) {
    modelFields.disabled = testButton.disabled = saveButton.disabled = busy;
  }
  function refreshProvider() {
    const selected = provider.value as Provider;
    customFields.hidden = customFields.disabled = selected !== 'custom';
    if (!saved) return;
    const fields = selected === 'custom' ? null : saved.presets[selected];
    if (fields) for (const key of modelKeys) input(key).value = fields[key];
    const sameAddress = input('baseURL').value.trim().replace(/\/$/, '') === saved.baseURL.replace(/\/$/, '');
    input('apiKey').placeholder = saved.hasKey && sameAddress ? '已保存，留空沿用' : '输入此供应商的 API Key';
  }
  provider.onchange = () => { input('apiKey').value = ''; refreshProvider(); };
  input('baseURL').oninput = refreshProvider;
  settingsForm.oninput = () => announce(settingsStatus, '');
  function formValues(): ModelForm {
    const selected = provider.value as Provider;
    const values: ModelForm = { provider: selected, apiKey: input('apiKey').value.trim() || undefined };
    if (selected === 'custom') for (const key of modelKeys) values[key] = input(key).value.trim();
    return values;
  }
  async function showSettings() {
    const revision = ++settingsRevision;
    saved = undefined;
    settingsForm.reset();
    lockSettings(true);
    refreshProvider();
    announce(settingsStatus, '');
    settingsDialog.showModal();
    try {
      const settings = await api.settings();
      if (revision !== settingsRevision) return;
      saved = settings;
      provider.value = settings.provider;
      for (const key of modelKeys) input(key).value = settings[key];
      refreshProvider();
      lockSettings(false);
    } catch (e) { if (revision === settingsRevision) announce(settingsStatus, messageOf(e)); }
  }
  for (const id of ['shelf-settings', 'chat-settings', 'key-guide']) el(id).onclick = () => void showSettings();
  document.querySelectorAll<HTMLElement>('[data-dismiss]').forEach(button => button.onclick = () => button.closest('dialog')?.close());
  settingsDialog.addEventListener('close', () => { settingsRevision++; input('apiKey').value = ''; });
  async function applySettings(probe: boolean) {
    if (!saved || modelFields.disabled || !settingsForm.reportValidity()) return;
    const values = formValues(), revision = settingsRevision;
    lockSettings(true);
    try {
      if (probe) {
        announce(settingsStatus, '正在测试连接…');
        const result = await api.testConnection(values);
        if (revision === settingsRevision) announce(settingsStatus, result.message);
      } else {
        await api.saveSettings(values);
        if (revision !== settingsRevision) return;
        guide.hidden = true;
        chatInfo('');
        settingsDialog.close();
        await slides.warning();
      }
    } catch (e) { if (revision === settingsRevision) announce(settingsStatus, messageOf(e)); }
    finally { if (revision === settingsRevision) lockSettings(false); }
  }
  testButton.onclick = () => void applySettings(true);
  settingsForm.onsubmit = event => { event.preventDefault(); void applySettings(false); };
  let downloadBusy = false;
  function downloadButton(book: CatalogBook, title: string, chapter?: string) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = title;
    button.onclick = async () => {
      if (downloadBusy) return;
      downloadBusy = true;
      catalogList.querySelectorAll('button').forEach(item => { item.disabled = true; });
      announce(catalogStatus, '正在下载并校验教材…');
      try {
        await api.download(book.id, chapter);
        await refreshShelf();
        announce(catalogStatus, '已加入书架。');
      } catch (e) { announce(catalogStatus, messageOf(e)); }
      finally { downloadBusy = false; catalogList.querySelectorAll('button').forEach(item => { item.disabled = false; }); }
    };
    return button;
  }
  async function loadCatalog() {
    catalogList.replaceChildren();
    announce(catalogStatus, '正在读取清单…');
    try {
      const { books, updates } = await api.catalog();
      void checkBookUpdates(updates);
      for (const book of books) {
        const row = document.createElement('section'), title = document.createElement('h3');
        title.textContent = book.title;
        row.append(title);
        if (book.archive) row.append(downloadButton(book, '下载整本'));
        for (const chapter of book.chapters) row.append(downloadButton(book, chapter.title || chapter.id, chapter.id));
        catalogList.append(row);
      }
      announce(catalogStatus, books.length ? '' : '这个书源还没有教材。');
    } catch (e) { announce(catalogStatus, messageOf(e)); }
  }
  el('show-catalog').onclick = () => { catalogDialog.showModal(); void loadCatalog(); };
  el('reload-catalog').onclick = () => { if (!downloadBusy) void loadCatalog(); };
  return {
    bindReader(next: Reader) {
      if (reader?.bookId !== next.bookId || reader.version !== next.version) resetChat();
      if (!(running && toolNavigated && reader?.bookId === next.bookId)) {
        sessionUnit = ''; question.value = ''; stopTurn(); sessions.leave(); send.disabled = true;
      }
      void board.leave(); selection.bind(next);
      reader = next; context = null; pinnedSelection = null; updateChip(); void slides.load(next.bookId);
    },
    leaveReader() {
      sessions.leave(); sessionUnit = '';
      void board.leave(); selection.bind(null);
      void slides.load(''); reader = null; context = null; control?.fail(new Error('阅读器已关闭。')); resetChat(); updateChip();
    }
  };
}
