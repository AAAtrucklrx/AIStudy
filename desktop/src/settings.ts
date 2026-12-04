import { randomUUID } from 'node:crypto';
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { webURL } from './catalog.js';

export interface Settings {
  apiKey: string; baseURL: string; model: string; visionModel: string; catalogURL: string;
}
type Stored = Omit<Settings,'apiKey'> & { encryptedKey: string };
const defaults: Stored = {
  encryptedKey:'', baseURL:'https://api.deepseek.com', model:'deepseek-flash', visionModel:'',
  catalogURL:'https://starry.xn--fiqy8y78zk5k.com/catalog.json'
};

async function read(userData: string): Promise<Stored> {
  let text: string;
  try { text = await readFile(join(userData,'companion-settings.json'),'utf8'); }
  catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return { ...defaults };
    throw error;
  }
  try {
    const row = JSON.parse(text);
    const values = { ...defaults };
    for (const key of Object.keys(defaults) as (keyof Stored)[]) {
      if (typeof row?.[key] !== 'string') throw new Error();
      values[key] = row[key];
    }
    return values;
  } catch { throw new Error('伴学设置文件内容无效。'); }
}

async function keyStorage() {
  const { safeStorage } = await import('electron');
  if (!(await safeStorage.isAsyncEncryptionAvailable())) throw new Error('系统密钥存储不可用，请解锁系统密钥环后再试。');
  return safeStorage;
}
export async function publicSettings(userData: string) {
  const { encryptedKey, ...settings } = await read(userData);
  return { ...settings, hasKey: Boolean(encryptedKey) };
}

export async function getSettings(userData: string): Promise<Settings> {
  const { encryptedKey, ...publicValues } = await read(userData);
  let apiKey = '';
  if (encryptedKey) {
    const storage = await keyStorage();
    try { apiKey = (await storage.decryptStringAsync(Buffer.from(encryptedKey,'base64'))).result; }
    catch { throw new Error('无法读取已保存的 API Key，请重新填写。'); }
  }
  return { ...publicValues, apiKey };
}

let pending = Promise.resolve();
export function saveSettings(userData: string, values: Partial<Settings>): Promise<void> {
  // Serialize the read–modify–rename so simultaneous catalog/model edits preserve both.
  const run = pending.then(async () => {
    const old = await read(userData);
    const next = { ...old };
    for (const key of ['baseURL','model','visionModel','catalogURL'] as const) {
      if (values[key] === undefined) continue;
      if (typeof values[key] !== 'string') throw new Error('模型与书源设置需要文本。');
      next[key] = values[key]!.trim();
    }
    next.baseURL = webURL(next.baseURL).replace(/\/$/, '');
    if (next.catalogURL) next.catalogURL = webURL(next.catalogURL);
    if (!next.model) throw new Error('请输入文本模型名称。');
    if (values.apiKey !== undefined && typeof values.apiKey !== 'string') throw new Error('API Key 格式无效。');
    const key = values.apiKey?.trim();
    if (old.encryptedKey && next.baseURL !== old.baseURL && !key) throw new Error('更改 Base URL 时需要重新输入 API Key。');
    if (key) {
      const storage = await keyStorage();
      next.encryptedKey = (await storage.encryptStringAsync(key)).toString('base64');
    }
    await mkdir(userData,{recursive:true});
    const tmp = join(userData,'.companion-' + randomUUID() + '.tmp');
    try {
      await writeFile(tmp,JSON.stringify(next) + '\n',{flag:'wx',mode:0o600});
      await rename(tmp,join(userData,'companion-settings.json'));
    } finally { await rm(tmp,{force:true}); }
  });
  pending = run.catch(() => {});
  return run;
}
