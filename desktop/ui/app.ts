import { initCompanion, type CompanionAPI } from "./companion.js";

export interface Entry { key: string; title: string; path: string; sha256: string }
export interface Book { id: string; title: string; latest: string; versions: { id: string; entries: Entry[] }[] }
type ImportKind = 'directory' | 'zip';
interface ShelfAPI extends CompanionAPI {
  state(): Promise<{ origin: string; books: Book[] }>;
  removeBook(id:string): Promise<boolean>;
  importBook(kind: ImportKind): Promise<Book | null>;
  checkRelease(): Promise<{ version: string; artifacts: { platform: string }[] } | null>;
  openRelease(platform: string): Promise<unknown>;
  bookUpdates(): Promise<string[]>;
  updateBook(id: string): Promise<unknown>;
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
let availableUpdates = new Set<string>();
const updating = new Set<string>();
let updateCheck = 0;
let shelfRead = 0;

function report(message: string) {
  notification.textContent = message;
  notification.hidden = !message;
}

async function checkRelease() {
  let release: Awaited<ReturnType<ShelfAPI['checkRelease']>>;
  try { release = await api.checkRelease(); } catch { return; }
  if (!release?.artifacts.length) return;
  const names: Record<string, string> = { 'win-nsis': 'Windows 安装包', 'win-x64': 'Windows 安装包', 'linux-appimage': 'AppImage', 'linux-deb': 'Deb 安装包' };
  const actions = byId('release-downloads');
  for (const { platform } of release.artifacts) {
    if (!names[platform]) continue;
    const download = document.createElement('button');
    download.type = 'button';
    download.textContent = '下载 ' + names[platform];
    download.onclick = async () => {
      download.disabled = true;
      try { await api.openRelease(platform); }
      catch (error) { report('打开下载链接失败。' + (error instanceof Error ? error.message : String(error))); }
      finally { download.disabled = false; }
    };
    actions.append(download);
  }
  if (!actions.childElementCount) return;
  byId('release-message').textContent = '伴学阅读器 ' + release.version + ' 已发布';
  byId('release-banner').hidden = false;
  byId('dismiss-release').onclick = () => { byId('release-banner').hidden = true; };
}

function showUpdate(card: HTMLElement) {
  const id = card.dataset.bookId!;
  const badge = card.querySelector<HTMLElement>('.book-update-badge')!;
  const action = card.querySelector<HTMLButtonElement>('.update-book')!;
  badge.hidden = action.hidden = !availableUpdates.has(id);
  action.disabled = updating.has(id);
  action.textContent = action.disabled ? '正在更新…' : '更新教材';
}

async function checkBookUpdates(known?: string[]) {
  const check = ++updateCheck;
  let ids: string[];
  try { ids = known ?? await api.bookUpdates(); } catch { return; }
  if (check !== updateCheck) return;
  availableUpdates = new Set(ids);
  document.querySelectorAll<HTMLElement>('#book-list .book-card').forEach(showUpdate);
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
  companion.bindReader({ bookId: book.id, version, entry: entry.key, entryPath:address.searchParams.get('entry')!, origin, goToEntry: key => {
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
  card.dataset.bookId = book.id;
  const cover = document.createElement('button');
  cover.className = 'book-cover';
  cover.type = 'button';
  cover.textContent = book.title;
  cover.setAttribute('aria-label', '阅读《' + book.title + '》');
  const controls = document.createElement('div');
  controls.className = 'book-controls';
  const versions = document.createElement('select');
  versions.setAttribute('aria-label', book.title + ' 教材版本');
  // Local imports use a content hash as the version. Keep its full identity in the value and tooltip.
  populate(versions, book.versions.map(v => [v.id, '版本 ' + (/^[a-f0-9]{20}$/.test(v.id) ? v.id.slice(0, 10) : v.id)]));
  versions.value = book.versions.some(v => v.id === book.latest) ? book.latest : (book.versions[0]?.id || '');
  const chapters = document.createElement('select');
  chapters.setAttribute('aria-label', book.title + ' 阅读章节');
  const open = document.createElement('button');
  open.type = 'button';
  open.className = 'read-action';
  open.textContent = '开始阅读 →';
  const entries = () => book.versions.find(v => v.id === versions.value)?.entries || [];
  const showVersion = () => {
    versions.title = versions.value;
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
  const badge = document.createElement('span'), update = document.createElement('button');
  badge.className = 'book-update-badge';
  badge.textContent = '有更新';
  update.className = 'update-book';
  update.type = 'button';
  update.onclick = async () => {
    if (updating.has(book.id)) return;
    updating.add(book.id);
    showUpdate(card);
    report('');
    try {
      await api.updateBook(book.id);
      availableUpdates.delete(book.id);
      await refresh();
    } catch (error) { report('更新失败。' + (error instanceof Error ? error.message : String(error))); }
    finally {
      updating.delete(book.id);
      document.querySelectorAll<HTMLElement>('#book-list .book-card').forEach(showUpdate);
    }
  };
  controls.append(versions, chapters, update, actions);
  card.append(cover, badge, controls);
  showUpdate(card);
  return card;
}

async function refresh() {
  const read = ++shelfRead;
  const state = await api.state();
  if (read !== shelfRead) return;
  origin = state.origin;
  byId('book-list').replaceChildren(...state.books.map(bookCard));
  byId('book-count').textContent = '共 ' + state.books.length + ' 本教材';
  byId('empty-shelf').hidden = state.books.length > 0;
  if (state.books.length) void checkBookUpdates();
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
const companion = initCompanion(api, refresh, checkBookUpdates);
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
void checkRelease();
