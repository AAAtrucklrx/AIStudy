import { initCompanion, type CompanionAPI } from "./companion.js";

export interface Entry { key: string; title: string; path: string; sha256: string }
export interface Book { id: string; title: string; latest: string; versions: { id: string; entries: Entry[] }[] }
type ImportKind = 'directory' | 'zip';
interface ShelfAPI extends CompanionAPI {
  state(): Promise<{ origin: string; books: Book[] }>;
  removeBook(id:string): Promise<boolean>;
  importBook(kind: ImportKind): Promise<Book | null>;
}
declare global { interface Window { desktop: ShelfAPI } }
const api = window.desktop;
const byId = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const shelf = byId('shelf');
const reader = byId('reader-panel');
const readerFrame = byId<HTMLIFrameElement>('reader-host');
const chapterMenu = byId<HTMLSelectElement>('reader-chapter');
const back = byId<HTMLButtonElement>('back-shelf');
const directory = byId<HTMLButtonElement>('import-dir');
const zip = byId<HTMLButtonElement>('import-zip');
const notification = byId('shelf-message');
let origin = '';
let lastOpened: HTMLButtonElement | null = null;

function report(message: string) {
  notification.textContent = message;
  notification.hidden = !message;
}

function chapterLabel(entry: Entry) {
  return entry.title && entry.title !== entry.key ? entry.key + ' · ' + entry.title : entry.key;
}

function populate(menu: HTMLSelectElement, options: [string, string][]) {
  menu.replaceChildren(...options.map(([key, title]) => new Option(title, key)));
}

function openEntry(book: Book, version: string, entries: Entry[], entry: Entry) {
  const address = new URL('/reader.html', origin);
  const segments = [book.id, ...entry.path.split('/')].map(encodeURIComponent);
  address.searchParams.set('entry', '/library/' + segments.join('/'));
  byId('reader-title').textContent = book.title;
  populate(chapterMenu, entries.map(item => [item.key, chapterLabel(item)]));
  chapterMenu.value = entry.key;
  chapterMenu.onchange = () => {
    const next = entries.find(item => item.key === chapterMenu.value);
    if (next) openEntry(book, version, entries, next);
  };
  companion.bindReader({ bookId: book.id, version, entry: entry.key, origin, goToEntry: key => {
    const target = entries.find(item => item.key === key);
    if (!target) throw new Error("教材中找不到章节 " + key);
    openEntry(book, version, entries, target);
  } });
  readerFrame.title = book.title + ' · ' + chapterLabel(entry);
  readerFrame.src = address.href;
  document.title = readerFrame.title + ' · AIStudy';
  const entering = reader.hidden;
  shelf.hidden = true;
  reader.hidden = false;
  if (entering) back.focus();
}

function bookCard(book: Book) {
  const card = document.createElement('article');
  card.className = 'book-card';
  const cover = document.createElement('button');
  cover.className = 'book-cover';
  cover.type = 'button';
  cover.textContent = book.title;
  cover.setAttribute('aria-label', '阅读《' + book.title + '》');
  const controls = document.createElement('div');
  controls.className = 'book-controls';
  const versions = document.createElement('select');
  versions.setAttribute('aria-label', book.title + ' 教材版本');
  populate(versions, book.versions.map(v => [v.id, '版本 ' + v.id]));
  versions.value = book.versions.some(v => v.id === book.latest) ? book.latest : (book.versions[0]?.id || '');
  const chapters = document.createElement('select');
  chapters.setAttribute('aria-label', book.title + ' 阅读章节');
  const open = document.createElement('button');
  open.type = 'button';
  open.className = 'read-action';
  open.textContent = '开始阅读 →';
  const entries = () => book.versions.find(v => v.id === versions.value)?.entries || [];
  const showVersion = () => {
    const items = entries();
    populate(chapters, items.map(entry => [entry.key, chapterLabel(entry)]));
    open.disabled = cover.disabled = !items.length;
  };
  const read = (trigger: HTMLButtonElement) => {
    const items = entries();
    const entry = items.find(item => item.key === chapters.value);
    if (entry) {
      lastOpened = trigger;
      openEntry(book, versions.value, items, entry);
    }
  };
  versions.onchange = showVersion;
  cover.onclick = () => read(cover);
  open.onclick = () => read(open);
  showVersion();
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'text-button remove-book';
  remove.textContent = '移除教材';
  remove.onclick = async () => {
    remove.disabled = true;
    report('');
    try {
      if (await api.removeBook(book.id)) await refresh();
    } catch (error) {
      report(error instanceof Error ? error.message : String(error));
      await refresh();
    } finally { remove.disabled = false; }
  };
  const actions = document.createElement('div');
  actions.className = 'book-actions';
  actions.append(open, remove);
  controls.append(versions, chapters, actions);
  card.append(cover, controls);
  return card;
}

async function refresh() {
  const state = await api.state();
  origin = state.origin;
  byId('book-list').replaceChildren(...state.books.map(bookCard));
  byId('book-count').textContent = '共 ' + state.books.length + ' 本教材';
  byId('empty-shelf').hidden = state.books.length > 0;
}

async function importBook(kind: ImportKind) {
  directory.disabled = zip.disabled = true;
  report('');
  try {
    const imported = await api.importBook(kind);
    if (imported) await refresh();
  } catch (error) {
    report('导入失败。' + (error instanceof Error ? error.message : String(error)));
  } finally {
    directory.disabled = zip.disabled = false;
  }
}
const companion = initCompanion(api, refresh);
directory.onclick = () => void importBook('directory');
zip.onclick = () => void importBook('zip');
back.onclick = () => {
  companion.leaveReader();
  readerFrame.removeAttribute('src');
  reader.hidden = true;
  shelf.hidden = false;
  document.title = 'AIStudy · 我的书架';
  lastOpened?.focus();
};
void refresh().catch(error => {
  byId('book-count').textContent = '书库读取失败';
  report(error instanceof Error ? error.message : String(error));
});
