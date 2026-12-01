import { createHash, randomUUID } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { copyFile, lstat, mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import JSZip from 'jszip';

export interface ReaderBlock {
  block_id: string;
  visible_text?: string;
  markdown?: string;
  raw_text?: string;
  anchor?: string;
}
export interface ReaderData {
  book: string;
  display_title?: string;
  tree?: { id?: string; title?: string }[];
  units: Record<string, { title?: string; reader_document?: { blocks?: ReaderBlock[] } }>;
  scope?: string[];
  concepts?: Record<string, unknown>;
}
export interface BookEntry { key: string; title: string; path: string; sha256: string }
export interface BookVersion { id: string; entries: BookEntry[] }
export interface Book { id: string; title: string; latest: string; versions: BookVersion[] }
export interface ImportOptions { bookId?: string; version?: string; title?: string; entry?: string }

export function parseReaderData(raw: string): ReaderData {
  const prefix = /^(?:\s|\/\*[\s\S]*?\*\/|\/\/[^\r\n]*(?:\r?\n|$))*window\.__DATA__\s*=\s*/.exec(raw);
  if (!prefix) throw Error('教材数据缺少 window.__DATA__ 赋值');
  try {
    const data = JSON.parse(raw.slice(prefix[0].length).trim().replace(/;$/, ''));
    if (typeof data.book !== 'string' || !data.book.trim() || !data.units ||
        typeof data.units !== 'object' || Array.isArray(data.units)) throw Error();
    return data;
  } catch { throw Error('教材 data/data.js 需要有效的 JSON、书籍标识和单元表'); }
}

function safePart(name: string) {
  if (!name || name === '.' || name === '..' || /[\\/:*?"<>|\x00-\x1f]/.test(name) ||
      /[. ]$/.test(name) || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(name)) {
    throw Error('无效的书库路径名称：' + name);
  }
  return name;
}
function key(value: string) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/.test(value)) throw Error('无效的书库标识：' + value);
  return safePart(value);
}
function missing(e: unknown) { return (e as NodeJS.ErrnoException).code === 'ENOENT'; }
async function statFile(file: string) {
  try {
    const stat = await lstat(file);
    if (stat.isSymbolicLink()) throw Error('书包内不允许符号链接：' + file);
    return stat;
  } catch (e) { if (missing(e)) return undefined; throw e; }
}

async function* files(root: string, relative = ''): AsyncGenerator<string> {
  for (const name of (await readdir(path.join(root, relative))).sort()) {
    const item = path.join(relative, safePart(name));
    const stat = await statFile(path.join(root, item));
    if (stat?.isDirectory()) yield* files(root, item);
    else if (stat?.isFile()) yield item;
    else throw Error('不支持的书包文件：' + item);
  }
}

async function extractZip(source: string, dest: string) {
  const archive = await JSZip.loadAsync(await readFile(source));
  const entries = Object.values(archive.files);
  if (entries.length > 50000) throw Error('ZIP 文件数量超过 50000');
  let bytes = 0;
  for (const entry of entries) {
    if (typeof entry.unixPermissions === 'number' && (entry.unixPermissions & 0o170000) === 0o120000) {
      throw Error('ZIP 内不允许符号链接：' + entry.name);
    }
    if (entry.dir) continue;
    const names = (entry.unsafeOriginalName ?? entry.name).split('/').map(safePart);
    const file = path.join(dest, ...names);
    await mkdir(path.dirname(file), { recursive: true });
    const sizeLimit = new Transform({
      transform(chunk: Buffer, _encoding, next) {
        bytes += chunk.length;
        if (bytes > 8 * 1024 ** 3) next(Error('ZIP 解压后超过 8 GiB'));
        else next(null, chunk);
      },
    });
    await pipeline(entry.nodeStream(), sizeLimit, createWriteStream(file, { flags: 'wx' }));
  }
}

async function isEntry(dir: string) {
  if (!(await statFile(path.join(dir, 'index.html')))?.isFile()) return false;
  if (!(await statFile(path.join(dir, 'data')))?.isDirectory()) return false;
  return !!(await statFile(path.join(dir, 'data', 'data.js')))?.isFile();
}

async function findEntries(root: string): Promise<string[]> {
  if (await isEntry(root)) return [root];
  const children = [];
  const entries = [];
  for (const name of (await readdir(root)).sort()) {
    if (name === '__MACOSX' || name.startsWith('.')) continue;
    const child = path.join(root, safePart(name));
    if (!(await statFile(child))?.isDirectory()) continue;
    children.push(child);
    if (await isEntry(child)) entries.push(child);
  }
  if (entries.length) return entries;
  if (children.length === 1) return findEntries(children[0]);
  throw Error('找不到同时含 index.html 与 data/data.js 的阅读入口');
}

async function treeHash(root: string) {
  const hash = createHash('sha256');
  for await (const relative of files(root)) {
    const digest = createHash('sha256');
    for await (const chunk of createReadStream(path.join(root, relative))) digest.update(chunk);
    hash.update(relative.split(path.sep).join('/')).update('\0').update(digest.digest());
  }
  return hash.digest('hex');
}

async function setBookVersion(dir: string, meta: {book:string; version:string; entry:string; title:string}) {
  await writeFile(path.join(dir, 'data/version.js'), 'window.__BOOK_VERSION__ = ' + JSON.stringify(meta) + ';\n');
  const index = path.join(dir, 'index.html');
  let html = await readFile(index, 'utf8');
  if (/<script\b[^>]*\bsrc\s*=\s*["'](?:\.\/)?data\/version\.js(?:[?#][^"']*)?["']/i.test(html)) return;
  const tag = '<script src="data/version.js"></script>\n';
  const head = /<head\b[^>]*>/i.exec(html);
  const offset = head ? head.index + head[0].length : Math.max(0, html.search(/<script\b/i));
  html = html.slice(0, offset) + tag + html.slice(offset);
  await writeFile(index, html);
}

async function manifest(dir: string): Promise<Book | undefined> {
  const file = path.join(dir,'book.json');
  if (!(await statFile(file))) return;
  try {
    const book = JSON.parse(await readFile(file, 'utf8'));
    if (book.id !== path.basename(dir) || !Array.isArray(book.versions)) throw Error();
    return book;
  } catch { throw Error('无法读取书库清单：' + file); }
}

export async function listBooks(userData: string): Promise<Book[]> {
  const root = path.join(userData, 'library/books');
  if (!(await statFile(root))) return [];
  const books = [];
  for (const name of (await readdir(root)).sort()) {
    const dir = path.join(root, name);
    if (!(await statFile(dir))?.isDirectory()) continue;
    const book = await manifest(dir);
    if (book) books.push(book);
  }
  return books;
}

// Imports share one writer in Electron's main process. Each manifest rename publishes a whole import.
let pending = Promise.resolve();
export function withLibraryWrite<T>(operation: () => Promise<T>): Promise<T> {
  const run = pending.then(operation);
  pending = run.then(() => {}, () => {});
  return run;
}
export function importBook(userData: string, source: string, options: ImportOptions = {}): Promise<Book> {
  return withLibraryWrite(() => importSource(userData, source, options));
}

async function importSource(userData: string, source: string, options: ImportOptions) {
  const library = path.resolve(userData, 'library');
  const info = await statFile(source);
  if (!info) throw Error('找不到选中的教材文件或目录');
  await mkdir(library, { recursive: true });
  if (info.isDirectory()) {
    const relation = path.relative(await realpath(source), await realpath(library));
    if (!relation || (!relation.startsWith('..' + path.sep) && relation !== '..' && !path.isAbsolute(relation))) {
      throw Error('请选择具体的教材目录，不能把书库所在的上级目录作为书包');
    }
  }
  const stage = await mkdtemp(path.join(library, '.import-'));
  try {
    let root = path.resolve(source);
    if (info.isFile()) {
      root = path.join(stage, 'unpacked');
      await mkdir(root);
      await extractZip(source, root);
    } else if (!info.isDirectory()) throw Error('请选择教材目录或 ZIP 文件');
    const sources = await findEntries(root);
    const entries = [];
    let bookId = '';
    let title = '';
    for (const src of sources) {
      const data = parseReaderData(await readFile(path.join(src, 'data/data.js'), 'utf8'));
      const id = key(data.book);
      if ((bookId && bookId !== id) || (options.bookId && options.bookId !== id)) throw Error('书包内的书籍标识与所选教材不匹配');
      bookId = id;
      title ||= options.title || data.display_title || id;
      const name = path.basename(src);
      const tree = Array.isArray(data.tree) ? data.tree : [];
      const inferred = tree.length === 1 && /^CH\d+$/i.test(tree[0]?.id ?? '') ? tree[0].id! : 'book';
      const entryKey = key(sources.length > 1 || /^(CH\d+|book)$/i.test(name) ? name : inferred);
      if (options.entry && entryKey !== options.entry) throw Error('ZIP 中的章节与书目清单不一致');
      const dir = path.join(stage, 'entries', entryKey);
      await mkdir(dir, { recursive: true });
      for await (const relative of files(src)) {
        const dest = path.join(dir, relative);
        await mkdir(path.dirname(dest), { recursive: true });
        await copyFile(path.join(src, relative), dest);
      }
      entries.push({ key: entryKey, title: entryKey === 'book' ? '全书' : tree[0]?.title || entryKey,
        dir, sourceHash: await treeHash(dir) });
    }
    const version = key(options.version ?? createHash('sha256').update(JSON.stringify(entries.map(e => [e.key, e.sourceHash]))).digest('hex').slice(0,20));
    const bookDir = path.join(library,'books',bookId);
    await mkdir(bookDir, { recursive:true });
    const book: Book = await manifest(bookDir) ?? { id:bookId, title, latest:version, versions:[] };
    const existing = book.versions.find(v => v.id === version);
    const versionRow: BookVersion = existing ?? { id:version, entries:[] };
    const versionDir = path.join(bookDir, version);
    await mkdir(versionDir, { recursive:true });
    const installed: string[] = [];
    const manifestTemp = path.join(stage, randomUUID() + '.json');
    try {
      for (const item of entries) {
        const target = path.join(versionDir, item.key);
        await setBookVersion(item.dir, { book:bookId, version, entry:item.key, title:book.title });
        const sha256 = await treeHash(item.dir);
        const previous = versionRow.entries.find(e => e.key === item.key);
        if (await statFile(target)) {
          if ((previous && previous.sha256 !== sha256) || await treeHash(target) !== sha256) {
            throw Error('已有章节内容不同，请使用新版本：' + item.key);
          }
        } else {
          if (previous) throw Error('书库清单中的章节缺失：' + item.key);
          await rename(item.dir, target);
          installed.push(target);
        }
        if (!previous) versionRow.entries.push({ key:item.key, title:item.title, path:[version,item.key,'index.html'].join('/'), sha256 });
      }
      if (!existing) book.versions.push(versionRow);
      versionRow.entries.sort((a,b) => a.key.localeCompare(b.key, 'en'));
      book.latest = version;
      await writeFile(manifestTemp, JSON.stringify(book, null, 2) + '\n');
      await rename(manifestTemp, path.join(bookDir,'book.json'));
    } catch (e) {
      for (const target of installed) await rm(target,{ recursive:true,force:true });
      throw e;
    }
    return book;
  } finally { await rm(stage, { recursive:true, force:true }); }
}

async function directoryAt(dir: string) {
  const info = await statFile(dir);
  if (!info) return false;
  if (!info.isDirectory() || await realpath(dir) !== dir) throw Error('书库目录路径无效：' + dir);
  return true;
}

// A crash after the book was moved out of the shelf leaves a confirmed deletion to finish.
export async function finishRemovals(userData: string) {
  const home = await realpath(userData);
  const pendingRoot = path.join(home, 'library', '.removing');
  if (!await directoryAt(pendingRoot)) return;
  for (const name of await readdir(pendingRoot)) {
    const id = key(name);
    const stage = path.join(pendingRoot, id);
    if (!await directoryAt(stage)) continue;
    const live = path.join(home, 'library/books', id);
    const workspace = path.join(home, 'workspaces', id);
    if (!await directoryAt(live) && await directoryAt(path.join(stage, 'book')) &&
        await directoryAt(workspace) && !await directoryAt(path.join(stage, 'workspace'))) {
      await rename(workspace, path.join(stage, 'workspace'));
    }
    await rm(stage, {recursive:true, force:true});
  }
}

export function removeBook(userData:string, bookId:string, confirm:(book:Book)=>Promise<boolean>) {
  return withLibraryWrite(async () => {
    const id = key(bookId);
    const home = await realpath(userData);
    const dir = path.join(home, 'library/books', id);
    if (!await directoryAt(dir)) throw Error('书架中找不到这本教材。');
    const book = await manifest(dir);
    if (!book) throw Error('找不到这本教材的书库清单。');
    if (!await confirm(book)) return false;
    const workspace = path.join(home, 'workspaces', id);
    const hasWorkspace = await directoryAt(workspace);
    await finishRemovals(home);
    const pendingRoot = path.join(home, 'library', '.removing');
    await mkdir(pendingRoot, {recursive:true});
    const stage = path.join(pendingRoot, id);
    await mkdir(stage);
    const moved = path.join(stage, 'book');
    try {
      await rename(dir, moved);
      try {
        if (hasWorkspace) await rename(workspace, path.join(stage, 'workspace'));
      } catch (e) {
        await rename(moved, dir);
        throw e;
      }
    } catch (e) {
      // If restoring the book fails, preserve its bytes for startup recovery.
      if (!await directoryAt(moved)) await rm(stage, {recursive:true,force:true});
      throw e;
    }
    try { await rm(stage, {recursive:true,force:true}); }
    catch { throw Error('教材已移出书架，部分文件仍待清理；重新打开应用后会继续清理。'); }
    return true;
  });
}
