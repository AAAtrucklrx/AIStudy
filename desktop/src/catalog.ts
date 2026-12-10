import { createHash, randomUUID } from 'node:crypto';
import { createWriteStream } from 'node:fs';
import { mkdir, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { importBook } from './library.js';

interface Archive { url: string; sha256: string }
export interface CatalogChapter extends Archive { id: string; title: string }
export interface CatalogBook {
  id: string; title: string; version: string; archive?: Archive; chapters: CatalogChapter[];
}
export interface Catalog { books: CatalogBook[] }

export function webURL(raw: string, base?: string): string {
  try {
    const url = new URL(raw, base);
    if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) return url.href;
  } catch { /* The same diagnostic covers invalid and unsupported URLs. */ }
  throw new Error('请输入有效的 HTTP(S) 地址，凭据请填写在 API Key 字段。');
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('书源清单条目格式有误。');
  return value as Record<string, unknown>;
}
function field(value: unknown, label: string) {
  if (typeof value !== 'string' || !value.trim()) throw new Error('书源清单缺少' + label + '。');
  return value.trim();
}
function id(value: unknown) {
  const result = field(value,'标识');
  if (!/^[a-z0-9][a-z0-9._-]{0,95}$/i.test(result)) throw new Error('书源清单中有无效标识。');
  return result;
}
function unique<T extends {id:string}>(rows: T[]): T[] {
  if (new Set(rows.map(row => row.id)).size !== rows.length) throw new Error('书源清单中有重复标识。');
  return rows;
}

export function parseCatalog(raw: unknown, source: string): Catalog {
  function archive(raw: unknown): Archive {
    const row = record(raw);
    const sha256 = field(row.sha256,'SHA-256').toLowerCase();
    if (!/^[a-f0-9]{64}$/.test(sha256)) throw new Error('书源清单中的 SHA-256 必须是 64 位十六进制。');
    return { url:webURL(field(row.url,'ZIP 地址'),source), sha256 };
  }
  const books = record(raw).books;
  if (!Array.isArray(books)) throw new Error('书源清单需要 books 数组。');
  return { books:unique(books.map(raw => {
    const row = record(raw);
    const rows = row.chapters ?? [];
    if (!Array.isArray(rows)) throw new Error('书源章节列表格式有误。');
    const chapters = unique(rows.map(raw => {
      const chapter = record(raw);
      return { id:id(chapter.id), title:field(chapter.title,'章节标题'), ...archive(chapter) };
    }));
    const full = row.archive === undefined ? undefined : archive(row.archive);
    if (!full && !chapters.length) throw new Error('教材清单需要整书或章节下载地址。');
    return { id:id(row.id), title:field(row.title,'教材标题'), version:id(row.version), archive:full, chapters };
  })) };
}

async function request(url: string, signal?: AbortSignal) {
  const response = await fetch(webURL(url), { signal }).catch(() => { throw new Error('书源连接失败，请检查网络与地址。'); });
  if (!response.ok) {
    await response.body?.cancel();
    throw new Error('书源请求失败，HTTP ' + response.status);
  }
  return response;
}
export async function getCatalog(url: string): Promise<Catalog> {
  const res = await request(url, AbortSignal.timeout(30000));
  let raw;
  try { raw = await res.json(); } catch { throw new Error('书源清单不是有效的 JSON。'); }
  return parseCatalog(raw,res.url);
}

export async function downloadBook(userData: string, catalogURL: string, bookId: string, entry?: string) {
  const catalog = await getCatalog(catalogURL);
  const book = catalog.books.find(book => book.id === bookId);
  if (!book) throw new Error('书源中找不到所选教材。');
  return downloadCatalogBook(userData, book, entry);
}

export async function downloadCatalogBook(userData: string, book: CatalogBook, entry?: string) {
  const bookId = book.id;
  const archive = entry === undefined ? book.archive : book.chapters.find(chapter => chapter.id === entry);
  if (!archive) throw new Error('书源未提供所选章节或整书 ZIP。');
  const library = join(userData,'library');
  await mkdir(library,{recursive:true});
  const tmp = join(library,'download-' + randomUUID() + '.tmp');
  try {
    const response = await request(archive.url);
    if (!response.body) throw new Error('下载的 ZIP 缺少响应正文。');
    const hash = createHash('sha256');
    const digest = new Transform({ transform(chunk, _encoding, next) { hash.update(chunk); next(null,chunk); } });
    await pipeline(Readable.fromWeb(response.body as import('node:stream/web').ReadableStream<Uint8Array>), digest,
      createWriteStream(tmp,{flags:'wx',mode:0o600}));
    if (hash.digest('hex') !== archive.sha256) throw new Error('ZIP 的 SHA-256 校验失败，已保留原书库。');
    return await importBook(userData,tmp,{ bookId, entry, version:book.version, title:book.title });
  } finally { await rm(tmp,{force:true}); }
}
