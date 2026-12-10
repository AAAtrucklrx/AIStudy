import { randomUUID } from 'node:crypto';
import { lstat, mkdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';

export function workspaceId(value: unknown): string {
  if (typeof value !== 'string' || !/^[\p{L}\p{N}][\p{L}\p{N}._-]*$/u.test(value)
      || Buffer.byteLength(value) > 220 || value.endsWith('.')
      || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(value)) {
    throw Error('工作区标识无效。');
  }
  return value;
}

async function fileKind(file: string, directory: boolean) {
  try {
    const info = await lstat(file);
    if ((directory ? !info.isDirectory() : !info.isFile()) || await realpath(file) !== file) {
      throw Error('工作区路径无效或包含符号链接。');
    }
    return true;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return false;
    throw error;
  }
}

export const regularFile = (file: string) => fileKind(file, false);
export const directoryExists = (dir: string) => fileKind(dir, true);

export async function safeDirectory(dir: string) {
  if (!await directoryExists(dir)) {
    try { await mkdir(dir, {mode:0o700}); }
    catch (error) { if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error; }
    if (!await directoryExists(dir)) throw Error('无法创建工作区目录。');
  }
  return dir;
}

export async function workspaceDir(home: string, bookId: string, area?: 'boards' | 'sessions') {
  const id = workspaceId(bookId);
  const root = await safeDirectory(join(await realpath(home), 'workspaces'));
  const book = await safeDirectory(join(root, id));
  return area ? safeDirectory(join(book, area)) : book;
}

export async function atomicWrite(file: string, data: string | Uint8Array) {
  await regularFile(file);
  const tmp = join(dirname(file), '.write-' + randomUUID() + '.tmp');
  try {
    await writeFile(tmp, data, {flag:'wx', mode:0o600});
    await rename(tmp, file);
  } finally { await rm(tmp, {force:true}); }
}
