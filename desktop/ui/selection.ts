type BookLocation = { bookId: string; version: string; entry: string; origin: string };
type Source = { entry: string; unitId: string; blockId: string; quote: string };
type Context = { unitId: string; selection: string; selectionBlockId: string; selectionIsFormula?: boolean; paperY?: number; selectionRect?: {x: number; y: number} };
export interface SelectionAPI {
  copyText(text: string): Promise<void>;
  submitFeedback(value: {book_id:string; version:string; entry:string; unit_id:string; block_id:string; selected_text:string; note:string}): Promise<number>;
}

export function initSelection(api: SelectionAPI, excerpt: (source: Source, markdown: string, placement: {paperY?:number}) => Promise<unknown> | void) {
  const el = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  const tools = el('selection-tools'), frame = el<HTMLIFrameElement>('reader-host');
  const dialog = el<HTMLDialogElement>('feedback-dialog'), form = el<HTMLFormElement>('feedback-form');
  const note = el<HTMLTextAreaElement>('feedback-note');
  let reader: BookLocation | null = null, source: Source | null = null;
  let report: {reader:BookLocation; source: Source} | null = null;
  let paperY: number | undefined;
  let awaitingCopy = false, selectedFormula = false;
  function status(message: string) {
    const node = el('board-status');
    node.textContent = message; node.hidden = !message;
  }
  async function copy(text: string) {
    try { await api.copyText(text); status('已复制。'); }
    catch (error) { status(String(error)); }
  }
  tools.onpointerdown = event => event.preventDefault();
  el('copy-selection').onclick = () => { if (source) void copy(source.quote); };
  el('copy-unit').onclick = () => {
    if (!reader) return;
    awaitingCopy = true;
    frame.contentWindow?.postMessage({type:'reader-copy-unit'}, reader.origin);
  };
  el('excerpt-selection').onclick = async () => {
    if (!source) return;
    try { await excerpt({...source}, selectedFormula ? '$$\n' + source.quote + '\n$$' : source.quote, {paperY}); }
    catch (error) { status(String(error)); }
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
      reader = next; source = report = null; tools.hidden = true; awaitingCopy = false;
      if (dialog.open) dialog.close();
    },
    update(context: Context) {
      paperY = context.paperY;
      selectedFormula = context.selectionIsFormula === true;
      source = reader && context.selection ? { entry: reader.entry, unitId: context.unitId, blockId: context.selectionBlockId, quote: context.selection } : null;
      tools.hidden = !source || !context.selectionRect;
      if (tools.hidden) return;
      const rect = frame.getBoundingClientRect(), point = context.selectionRect!;
      tools.style.left = Math.max(4, Math.min(innerWidth - tools.offsetWidth - 4, rect.left + rect.width * point.x - tools.offsetWidth / 2)) + 'px';
      tools.style.top = Math.max(4, Math.min(innerHeight - tools.offsetHeight - 4, rect.top + rect.height * point.y + 5)) + 'px';
    },
    copied(text: unknown) {
      if (!awaitingCopy) return;
      awaitingCopy = false;
      if (typeof text === 'string' && text) void copy(text);
      else status('当前章节没有可复制的正文。');
    }
  };
}
