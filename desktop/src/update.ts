import { downloadCatalogBook, getCatalog, type CatalogBook } from './catalog.js';
import { listBooks, type Book } from './library.js';
import { starryBase } from './settings.js';

function parseVersion(text: unknown) {
  if (typeof text !== 'string' || text.length > 256) return null;
  const match = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/.exec(text);
  if (!match || match[0] !== text) return null;
  const pre = match[4]?.split('.') ?? [];
  if (pre.some(part => /^0\d+$/.test(part))) return null;
  return { core: match.slice(1,4).map(part => BigInt(part)), pre };
}

function compareVersions(left: unknown, right: unknown): number | null {
  const a = parseVersion(left), b = parseVersion(right);
  if (!a || !b) return null;
  for (let i = 0; i < a.core.length; i++) {
    if (a.core[i] !== b.core[i]) return a.core[i] > b.core[i] ? 1 : -1;
  }
  if (!a.pre.length || !b.pre.length) return Number(!a.pre.length) - Number(!b.pre.length);
  for (let i = 0; i < Math.min(a.pre.length,b.pre.length); i++) {
    const x = a.pre[i], y = b.pre[i];
    if (x === y) continue;
    const numericX = /^\d+$/.test(x), numericY = /^\d+$/.test(y);
    if (numericX !== numericY) return numericX ? -1 : 1;
    if (numericX) return BigInt(x) > BigInt(y) ? 1 : -1;
    return x > y ? 1 : -1;
  }
  return a.pre.length - b.pre.length;
}

export function validatedReleaseURL(value: string) {
  const base = new URL(starryBase() + '/');
  let url: URL;
  try {
    if (typeof value !== 'string' || !value.trim()) throw new Error();
    url = new URL(value, base);
  } catch { throw new Error('安装包地址无效。'); }
  if (url.origin !== base.origin || url.username || url.password ||
      !(url.protocol === 'https:' || (url.protocol === 'http:' && url.hostname === '127.0.0.1'))) {
    throw new Error('安装包地址必须来自当前 Starry 服务器。');
  }
  return url.href;
}

export async function checkRelease(currentVersion: string, platform: NodeJS.Platform = process.platform, appImage = Boolean(process.env.APPIMAGE)) {
  const formats = platform === 'win32' ? ['win-nsis','win-x64'] : platform === 'linux' ?
    (appImage ? ['linux-appimage','linux-deb'] : ['linux-deb','linux-appimage']) : [];
  if (!formats.length) return null;
  const res = await fetch(starryBase() + '/releases/latest.json', { signal: AbortSignal.timeout(8000), redirect:'error' });
  if (!res.ok) { await res.body?.cancel(); throw new Error('无法获取客户端版本。'); }
  const manifest = await res.json();
  const order = compareVersions(manifest?.version, currentVersion);
  if (order === null || order <= 0 || !Array.isArray(manifest.artifacts)) return null;
  for (const format of formats) {
    for (const artifact of manifest.artifacts) {
      if (artifact?.platform !== format) continue;
      try { return { version: manifest.version as string, platform: format, url: validatedReleaseURL(artifact.url) }; }
      catch { /* An unusable installer should not hide other compatible formats. */ }
    }
  }
  return null;
}

// Starry also accepts arbitrary edition names and older catalogs commonly use v1 or v1.2.
function comparableEdition(value: string) {
  const text = value.replace(/^v/, '');
  const short = /^(\d+)(?:\.(\d+))?$/.exec(text);
  return short ? [short[1], short[2] ?? '0', '0'].join('.') : text;
}

function downloadsFor(book: Book, remote: CatalogBook): (string | undefined)[] {
  const target = book.versions.find(version => version.id === remote.version);
  if (remote.version !== book.latest) {
    const order = compareVersions(comparableEdition(remote.version), comparableEdition(book.latest));
    if (order !== null ? order <= 0 : !!target) return [];
    if (remote.archive && !target) return [undefined];
  }
  const installed = new Set(target?.entries.map(entry => entry.key));
  return remote.chapters.map(chapter => chapter.id).filter(id => !installed.has(id));
}

export function bookNeedsUpdate(local: Book, remote: CatalogBook): boolean {
  return local.id === remote.id && downloadsFor(local, remote).length > 0;
}

export async function listBookUpdates(userData: string): Promise<string[]> {
  const books = await listBooks(userData);
  if (!books.length) return [];
  const catalog = await getCatalog(starryBase() + '/catalog.json');
  return books.filter(book => {
    const remote = catalog.books.find(entry => entry.id === book.id);
    return remote && bookNeedsUpdate(book, remote);
  }).map(book => book.id);
}

export async function updateInstalledBook(userData: string, bookId: string): Promise<void> {
  const installed = (await listBooks(userData)).find(book => book.id === bookId);
  if (!installed) throw new Error('教材尚未加入书架。');
  const catalog = await getCatalog(starryBase() + '/catalog.json');
  const remote = catalog.books.find(entry => entry.id === bookId);
  if (!remote) throw new Error('书源中找不到所选教材。');
  let book = installed;
  const downloads = downloadsFor(book, remote);
  for (const entry of downloads) book = await downloadCatalogBook(userData, remote, entry);
  if (downloads.includes(undefined)) {
    // A full-book ZIP can contain a single reading entry. Add any separately published chapters.
    for (const chapter of downloadsFor(book, remote)) await downloadCatalogBook(userData, remote, chapter);
  }
}
