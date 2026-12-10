import { createHash, randomUUID } from 'node:crypto';
import { mkdtemp, readFile, readdir, realpath, rename, rm, stat } from 'node:fs/promises';
import { basename, dirname, join, resolve } from 'node:path';
import { Writable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { crc32 } from 'node:zlib';
import JSZip from 'jszip';
import { withLibraryWrite } from './library.js';
import { atomicWrite, directoryExists, regularFile, safeDirectory, workspaceDir, workspaceId } from './workspace.js';

interface Card {
  id:string; kind:'note'|'excerpt'|'image'|'ai'; x:number; y:number; w:number; h:number;
  title:string; markdown:string; imageAsset?:string; createdAt:number; updatedAt:number;
  source?:{entry:string; unitId:string; blockId?:string; quote?:string};
}
interface Board {
  schemaVersion:1; bookId:string; unitId:string; viewport:{x:number; y:number; scale:number};
  cards:Card[]; edges:{id:string; from:string; to:string; label?:string}[]; strokes:unknown[];
}

const MIB = 1024 * 1024;
const BOARD_LIMIT = 16 * MIB, IMAGE_LIMIT = 32 * MIB, BACKUP_LIMIT = 256 * MIB;
const assetPattern = /^assets\/[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}\.png$/;

function imageName(value: unknown): string {
  if (typeof value !== 'string' || !assetPattern.test(value)) throw Error('白板图片路径无效。');
  workspaceId(value.slice('assets/'.length));
  return value;
}

function ensure(condition: unknown, message: string): asserts condition {
  if (!condition) throw Error(message);
}

function checkedBoard(board:Board, bookId:string, unitId:string) {
  ensure(board?.schemaVersion === 1 && board.bookId === bookId && board.unitId === unitId, '白板格式或书节标识不匹配。');
  workspaceId(bookId); workspaceId(unitId);
  const v = board.viewport;
  ensure(v && [v.x,v.y,v.scale].every(Number.isFinite) && v.scale >= 0.35 && v.scale <= 2.5, '白板视口无效。');
  ensure(Array.isArray(board.cards) && Array.isArray(board.edges) && Array.isArray(board.strokes), '白板数据不完整。');
  const ids = new Set<string>();
  for (const card of board.cards) {
    ensure(card && ['note','excerpt','image','ai'].includes(card.kind), '白板卡片类型无效。');
    workspaceId(card.id);
    ensure(!ids.has(card.id) && [card.x,card.y,card.w,card.h,card.createdAt,card.updatedAt].every(Number.isFinite)
      && card.w > 0 && card.h > 0 && typeof card.markdown === 'string' && typeof card.title === 'string', '白板卡片数据无效。');
    ids.add(card.id);
    if (card.kind === 'image' || card.imageAsset !== undefined) imageName(card.imageAsset);
    if (card.source !== undefined) {
      ensure(card.source && typeof card.source.entry === 'string' && typeof card.source.unitId === 'string', '卡片来源无效。');
      workspaceId(card.source.entry); workspaceId(card.source.unitId);
      for (const text of [card.source.blockId, card.source.quote]) ensure(text === undefined || typeof text === 'string', '卡片来源无效。');
    }
  }
  const edges = new Set<string>();
  for (const edge of board.edges) {
    ensure(edge && ids.has(edge.from) && ids.has(edge.to) && edge.from !== edge.to
      && !edges.has(edge.id) && (edge.label === undefined || typeof edge.label === 'string'), '白板连线无效。');
    edges.add(workspaceId(edge.id));
  }
  return board;
}

function images(board: Board) {
  return new Set(board.cards.flatMap(card => card.imageAsset ? [card.imageAsset] : []));
}

async function boardsDir(home: string, bookId: string) {
  const book = await workspaceDir(home, bookId);
  const live = join(book, 'boards'), previous = join(book, '.boards-previous');
  // Restore the last committed directory if the app stopped in the middle of an import.
  if (await directoryExists(previous)) {
    if (await directoryExists(live)) await rm(previous, {recursive:true});
    else await rename(previous,live);
  }
  return safeDirectory(live);
}

async function boundedFile(file: string, limit: number) {
  if (!await regularFile(file)) throw Object.assign(Error('白板文件不存在。'), {code:'ENOENT'});
  ensure((await stat(file)).size <= limit, '白板文件过大。');
  return readFile(file);
}

async function readUnit(dir:string, bookId:string, unitId:string): Promise<Board> {
  const file = join(dir, workspaceId(unitId) + '.json');
  if (await regularFile(file)) return checkedBoard(JSON.parse((await boundedFile(file,BOARD_LIMIT)).toString('utf8')),bookId,unitId);
  return {schemaVersion:1, bookId, unitId, viewport:{x:0,y:0,scale:1}, cards:[], edges:[], strokes:[]};
}

export function loadBoard(home:string, bookId:string, unitId:string) {
  return withLibraryWrite(async () => readUnit(await boardsDir(home,bookId),bookId,unitId));
}

export function saveBoard(home: string, board: Board) {
  return withLibraryWrite(async () => {
    const {bookId,unitId} = checkedBoard(board,board?.bookId,board?.unitId);
    const json = JSON.stringify(board);
    ensure(Buffer.byteLength(json) <= BOARD_LIMIT, '本节白板数据过大。');
    const dir = await boardsDir(home,bookId);
    const next = images(board);
    for (const ref of next) ensure(await regularFile(join(dir,ref)), '卡片引用的图片不存在。');
    const unused = images(await readUnit(dir,bookId,unitId));
    for (const ref of next) unused.delete(ref);
    if (unused.size) {
      for (const name of await readdir(dir)) {
        if (name === unitId + '.json' || !name.endsWith('.json')) continue;
        for (const ref of images(await readUnit(dir,bookId,name.slice(0,-5)))) unused.delete(ref);
      }
    }
    await atomicWrite(join(dir,unitId + '.json'),json + '\n');
    // Only consider a previously referenced image. A newly pasted image may still be awaiting its first save.
    for (const ref of unused) if (await regularFile(join(dir,ref))) await rm(join(dir,ref));
  });
}

function pngBytes(input: unknown): Buffer {
  let bytes:Buffer;
  if (typeof input === 'string') {
    ensure(input.length <= IMAGE_LIMIT * 4 / 3 + 40 && /^data:image\/png;base64,[a-zA-Z0-9+/]+=*$/.test(input),'请粘贴 PNG 图片。');
    bytes = Buffer.from(input.slice('data:image/png;base64,'.length),'base64');
  } else if (input instanceof Uint8Array || input instanceof ArrayBuffer) {
    ensure(input.byteLength <= IMAGE_LIMIT,'图片文件过大。');
    bytes = Buffer.from(input instanceof ArrayBuffer ? new Uint8Array(input) : input);
  } else throw Error('请粘贴 PNG 图片。');
  ensure(bytes.length >= 45 && bytes.length <= IMAGE_LIMIT && bytes.subarray(0,8).toString('hex') === '89504e470d0a1a0a'
    && bytes.readUInt32BE(8) === 13 && bytes.toString('ascii',12,16) === 'IHDR','PNG 图片无效。');
  const pixels = bytes.readUInt32BE(16) * bytes.readUInt32BE(20);
  ensure(pixels > 0 && pixels <= 64 * MIB,'图片尺寸过大或无效。');
  let hasData = false;
  for (let offset = 8; offset + 12 <= bytes.length;) {
    const size = bytes.readUInt32BE(offset), end = offset + 8 + size;
    ensure(end + 4 <= bytes.length && crc32(bytes.subarray(offset + 4,end)) === bytes.readUInt32BE(end),'PNG 图片不完整。');
    const type = bytes.toString('ascii',offset+4,offset+8);
    if (type === 'IDAT' && size) hasData = true;
    if (type === 'IEND') {
      ensure(size === 0 && end + 4 === bytes.length && hasData,'PNG 图片不完整。');
      return bytes;
    }
    offset = end + 4;
  }
  throw Error('PNG 图片不完整。');
}

export function saveBoardImage(home:string, bookId:string, input:unknown) {
  return withLibraryWrite(async () => {
    const bytes = pngBytes(input);
    const dir = await boardsDir(home,bookId);
    await safeDirectory(join(dir,'assets'));
    const ref = 'assets/' + randomUUID() + '.png';
    await atomicWrite(join(dir,ref),bytes);
    return ref;
  });
}

export function readBoardImage(home:string, bookId:string, ref:string) {
  return withLibraryWrite(async () => {
    const dir = await boardsDir(home,bookId);
    const bytes = pngBytes(await boundedFile(join(dir,imageName(ref)),IMAGE_LIMIT));
    return 'data:image/png;base64,' + bytes.toString('base64');
  });
}

function hash(bytes: Buffer) {
  return createHash('sha256').update(bytes).digest('hex');
}

export function exportBoards(home:string, bookId:string, destination:string) {
  return withLibraryWrite(async () => {
    const dir = await boardsDir(home,bookId);
    const zip = new JSZip(), assets = new Set<string>();
    const hashes:Record<string,string> = {};
    let total = 0, files = 0;
    function add(name:string, bytes:Buffer) {
      total += bytes.length;
      ensure(total <= BACKUP_LIMIT && ++files <= 10000, '整书白板备份过大。');
      hashes[name] = hash(bytes);
      zip.file(name,bytes);
    }
    for (const name of await readdir(dir)) {
      if (!name.endsWith('.json')) continue;
      const board = await readUnit(dir, bookId, name.slice(0,-5));
      for (const ref of images(board)) assets.add(ref);
      add('boards/' + name, Buffer.from(JSON.stringify(board)));
    }
    for (const ref of assets) add('boards/' + ref,pngBytes(await boundedFile(join(dir,ref),IMAGE_LIMIT)));
    zip.file('manifest.json',JSON.stringify({schemaVersion:1,bookId,hashes}));
    const bytes = await zip.generateAsync({type:'nodebuffer',compression:'DEFLATE'});
    ensure(bytes.length <= BACKUP_LIMIT,'整书白板备份过大。');
    await atomicWrite(await dialogFile(destination),bytes);
  });
}

async function dialogFile(file: string) {
  const path = resolve(file);
  return join(await realpath(dirname(path)), basename(path));
}

async function unzipBytes(entry:JSZip.JSZipObject, limit:number) {
  let size = 0;
  const parts:Buffer[] = [];
  await pipeline(entry.nodeStream(), new Writable({
    write(chunk: Buffer, _encoding, done) {
      size += chunk.length;
      if (size > limit) return done(Error('ZIP 解压后超过白板备份大小限制。'));
      parts.push(chunk);
      done();
    }
  }));
  return Buffer.concat(parts,size);
}

export function importBoards(home:string, bookId:string, source:string) {
  return withLibraryWrite(async () => {
    workspaceId(bookId);
    const zip = await JSZip.loadAsync(await boundedFile(await dialogFile(source),BACKUP_LIMIT));
    const entries = Object.values(zip.files);
    ensure(entries.length <= 10003, '白板备份内的文件过多。');
    const manifest = zip.file('manifest.json');
    ensure(manifest, '白板备份缺少清单。');
    const meta = JSON.parse((await unzipBytes(manifest,4*MIB)).toString('utf8'));
    ensure(meta?.schemaVersion === 1 && meta.bookId === bookId && meta.hashes && typeof meta.hashes === 'object'
      && !Array.isArray(meta.hashes),'白板备份与当前教材不匹配。');
    const live = await boardsDir(home,bookId);
    const stage = await mkdtemp(join(dirname(live),'.import-boards-'));
    const previous = join(dirname(live),'.boards-previous');
    try {
      const refs = new Set<string>(), assets = new Set<string>(), names = new Set<string>();
      let total = 0;
      for (const entry of entries) {
        ensure(!entry.unsafeOriginalName || entry.name === entry.unsafeOriginalName,'白板备份路径无效。');
        ensure(typeof entry.unixPermissions !== 'number' || (entry.unixPermissions & 0o170000) !== 0o120000,'白板备份禁止符号链接。');
        if (entry.dir) {
          ensure(entry.name === 'boards/' || entry.name === 'boards/assets/','白板备份目录无效。');
          continue;
        }
        if (entry.name === 'manifest.json') continue;
        ensure(entry.name.startsWith('boards/') && Object.hasOwn(meta.hashes,entry.name),'白板备份含有未知文件。');
        const name = entry.name.slice(7), lower = name.toLowerCase();
        ensure(!names.has(lower),'白板备份存在同名文件。');
        names.add(lower);
        const isAsset = name.startsWith('assets/');
        const bytes = await unzipBytes(entry, Math.min(BACKUP_LIMIT - total, isAsset ? IMAGE_LIMIT : BOARD_LIMIT));
        total += bytes.length;
        ensure(hash(bytes) === meta.hashes[entry.name], '白板备份文件校验失败。');
        if (isAsset) {
          assets.add(imageName(name));
          pngBytes(bytes);
          await safeDirectory(join(stage,'assets'));
        } else {
          ensure(name.endsWith('.json'), '白板文件名无效。');
          const unitId = workspaceId(name.slice(0,-5));
          const board = checkedBoard(JSON.parse(bytes.toString('utf8')),bookId,unitId);
          for (const ref of images(board)) refs.add(ref);
        }
        await atomicWrite(join(stage,name),bytes);
      }
      ensure(names.size === Object.keys(meta.hashes).length && refs.size === assets.size
        && [...refs].every(ref=>assets.has(ref)), '白板备份文件或图片引用不完整。');
      await rename(live,previous);
      try { await rename(stage,live); }
      catch (error) { await rename(previous,live); throw error; }
      await rm(previous,{recursive:true});
    } finally { await rm(stage,{recursive:true,force:true}); }
  });
}
