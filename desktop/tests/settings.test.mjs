import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { publicSettings, saveSettings } from '../dist/settings.js';

async function workspace(t) {
  const dir = await mkdtemp(join(tmpdir(), 'aifs-settings-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  return dir;
}

test('new settings start with DeepSeek and switch to each named preset', async t => {
  const dir = await workspace(t);
  const first = await publicSettings(dir);
  assert.equal(first.provider, 'deepseek');
  assert.equal(first.model, 'deepseek-chat');
  assert.equal(first.hasKey, false);
  await saveSettings(dir, { provider: 'dashscope' });
  const ali = await publicSettings(dir);
  assert.equal(ali.provider, 'dashscope');
  assert.equal(ali.baseURL, 'https://dashscope.aliyuncs.com/compatible-mode/v1');
  assert.equal(ali.model, 'qwen-plus');
  assert.equal(ali.visionModel, 'qwen-vl-max');
  await saveSettings(dir, { provider: 'siliconflow', baseURL: 'https://ignored.invalid' });
  const silicon = await publicSettings(dir);
  assert.equal(silicon.baseURL, 'https://api.siliconflow.cn/v1');
  assert.equal(silicon.model, 'deepseek-ai/DeepSeek-V3');
  await assert.rejects(saveSettings(dir, { provider: 'constructor' }), /供应商/);
  assert.equal((await publicSettings(dir)).provider, 'siliconflow');
});

test('legacy exact preset is inferred and a customized model survives resaving', async t => {
  const dir = await workspace(t);
  const path = join(dir, 'companion-settings.json');
  const row = { baseURL: 'https://api.deepseek.com/', model: 'deepseek-chat', visionModel: '',
    encryptedKey: 'opaque', catalogURL: 'https://old.invalid/catalog.json' };
  await writeFile(path, JSON.stringify(row));
  assert.equal((await publicSettings(dir)).provider, 'deepseek');
  await writeFile(path, JSON.stringify({ ...row, model: 'deepseek-flash' }));
  const old = await publicSettings(dir);
  assert.equal(old.provider, 'custom');
  assert.equal(old.model, 'deepseek-flash');
  assert.equal(old.hasKey, true);
  assert.equal(old.encryptedKey, undefined);
  await saveSettings(dir, { provider: 'custom', visionModel: 'old-vision' });
  const saved = JSON.parse(await readFile(path, 'utf8'));
  assert.equal(saved.provider, 'custom');
  assert.equal(saved.model, 'deepseek-flash');
  assert.equal(saved.encryptedKey, 'opaque');
  await assert.rejects(saveSettings(dir, { provider: 'dashscope' }), /重新输入 API Key/);
  assert.equal((await publicSettings(dir)).baseURL, 'https://api.deepseek.com');
});

test('only the internal Starry base determines the catalog, including after saves', async t => {
  const dir = await workspace(t);
  const env = process.env.AIFS_STARRY_BASE_URL;
  t.after(() => {
    if (env === undefined) delete process.env.AIFS_STARRY_BASE_URL;
    else process.env.AIFS_STARRY_BASE_URL = env;
  });
  delete process.env.AIFS_STARRY_BASE_URL;
  await saveSettings(dir, { catalogURL: 'https://discard.invalid/other.json' });
  assert.equal((await publicSettings(dir)).catalogURL, 'https://starry.xn--fiqy8y78zk5k.com/catalog.json');
  process.env.AIFS_STARRY_BASE_URL = 'http://127.0.0.1:3210/';
  assert.equal((await publicSettings(dir)).catalogURL, 'http://127.0.0.1:3210/catalog.json');
  process.env.AIFS_STARRY_BASE_URL = 'file:///outside';
  await assert.rejects(publicSettings(dir), /地址/);
});
