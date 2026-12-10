import { randomUUID } from 'node:crypto';
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { webURL } from './catalog.js';

export const presets = {
  deepseek: { baseURL: 'https://api.deepseek.com', model: 'deepseek-chat', visionModel: '' },
  dashscope: { baseURL: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus', visionModel: 'qwen-vl-max' },
  siliconflow: { baseURL: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3', visionModel: '' },
};
type Provider = keyof typeof presets | 'custom';
interface ModelSettings { provider: Provider; baseURL: string; model: string; visionModel: string }
export interface Settings extends ModelSettings { apiKey: string; catalogURL: string }
type Stored = ModelSettings & { encryptedKey: string };

export function starryBase(): string {
  const url = new URL(webURL(process.env.AIFS_STARRY_BASE_URL ?? 'https://starry.xn--fiqy8y78zk5k.com'));
  if (url.search || url.hash || (url.protocol === 'http:' && url.hostname !== '127.0.0.1')) {
    throw new Error('Starry 地址需要 HTTPS，或使用本机 http://127.0.0.1 调试地址。');
  }
  return url.href.replace(/\/+$/, '');
}

function checkProvider(value: unknown): Provider {
  if (value === 'custom' || (typeof value === 'string' && Object.hasOwn(presets, value))) return value as Provider;
  throw new Error('模型供应商无效。');
}

function modelFields(values: Pick<ModelSettings, 'baseURL' | 'model' | 'visionModel'>) {
  const { baseURL, model, visionModel } = values;
  if (typeof baseURL !== 'string' || typeof model !== 'string' || typeof visionModel !== 'string') {
    throw new Error('模型与接口地址需要文本。');
  }
  if (!model.trim()) throw new Error('请输入文本模型名称。');
  return { baseURL: webURL(baseURL.trim()).replace(/\/+$/, ''), model: model.trim(), visionModel: visionModel.trim() };
}

function inferProvider(fields: ReturnType<typeof modelFields>): Provider {
  for (const [name, preset] of Object.entries(presets)) {
    if (fields.baseURL === preset.baseURL && fields.model === preset.model && fields.visionModel === preset.visionModel) {
      return name as Provider;
    }
  }
  return 'custom';
}

export function resolveModelSettings(
  old: ModelSettings & { encryptedKey?: string; hasKey?: boolean; apiKey?: string },
  values: Partial<Settings>
): ModelSettings {
  if (!values || typeof values !== 'object' || Array.isArray(values)) throw new Error('模型设置无效。');
  if (values.apiKey !== undefined && typeof values.apiKey !== 'string') throw new Error('API Key 格式无效。');
  // Callers predating provider selection may still supply the individual fields.
  const editsFields = values.baseURL !== undefined || values.model !== undefined || values.visionModel !== undefined;
  const provider = values.provider === undefined ? (editsFields ? 'custom' : old.provider) : checkProvider(values.provider);
  const fields = provider === 'custom' ? modelFields({
    baseURL: values.baseURL === undefined ? old.baseURL : values.baseURL,
    model: values.model === undefined ? old.model : values.model,
    visionModel: values.visionModel === undefined ? old.visionModel : values.visionModel,
  }) : presets[provider];
  if ((old.encryptedKey || old.hasKey || old.apiKey) && fields.baseURL !== old.baseURL && !values.apiKey?.trim()) {
    throw new Error('更改 Base URL 时需要重新输入 API Key。');
  }
  return { provider, ...fields };
}

async function read(userData: string): Promise<Stored> {
  let text: string;
  try { text = await readFile(join(userData, 'companion-settings.json'), 'utf8'); }
  catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return { provider: 'deepseek', ...presets.deepseek, encryptedKey: '' };
    throw error;
  }
  try {
    const row = JSON.parse(text);
    if (typeof row?.encryptedKey !== 'string') throw new Error();
    const fields = modelFields(row);
    const provider = row.provider === undefined ? inferProvider(fields) : checkProvider(row.provider);
    return { provider, ...fields, encryptedKey: row.encryptedKey };
  } catch { throw new Error('伴学设置文件内容无效。'); }
}

async function keyStorage() {
  const { safeStorage } = await import('electron');
  if (!(await safeStorage.isAsyncEncryptionAvailable())) throw new Error('系统密钥存储不可用，请解锁系统密钥环后再试。');
  return safeStorage;
}
export async function publicSettings(userData: string) {
  const { encryptedKey, ...settings } = await read(userData);
  return { ...settings, presets, hasKey: Boolean(encryptedKey), catalogURL: starryBase() + '/catalog.json' };
}

export async function getSettings(userData: string): Promise<Settings> {
  const { encryptedKey, ...publicValues } = await read(userData);
  let apiKey = '';
  if (encryptedKey) {
    const storage = await keyStorage();
    try { apiKey = (await storage.decryptStringAsync(Buffer.from(encryptedKey,'base64'))).result; }
    catch { throw new Error('无法读取已保存的 API Key，请重新填写。'); }
  }
  return { ...publicValues, apiKey, catalogURL: starryBase() + '/catalog.json' };
}

let pending = Promise.resolve();
export function saveSettings(userData: string, values: Partial<Settings>): Promise<void> {
  // Serialize the read–modify–rename so a concurrent edit reads the latest settings.
  const run = pending.then(async () => {
    const old = await read(userData);
    const next = { ...resolveModelSettings(old, values), encryptedKey: old.encryptedKey };
    const key = values.apiKey?.trim();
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
