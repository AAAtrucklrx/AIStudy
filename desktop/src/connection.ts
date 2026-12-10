import { getSettings, publicSettings, resolveModelSettings, type Settings } from './settings.js';

export async function testConnection(userData: string, form: Partial<Settings> = {}) {
  const supplied = form.apiKey?.trim();
  const current = supplied ? await publicSettings(userData) : await getSettings(userData);
  const { baseURL, model } = resolveModelSettings(current, form);
  const key = supplied || ('apiKey' in current ? current.apiKey : '');
  const failure = (message: string) => ({ ok: false, message });
  if (!key) return failure('请先填写 API Key。');
  const start = performance.now();
  try {
    const response = await fetch(baseURL + '/chat/completions', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(12000),
      headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, messages: [{ role: 'user', content: 'Hi' }], max_tokens: 1, stream: false })
    });
    if (response.status === 401 || response.status === 403) {
      await response.body?.cancel();
      return failure('鉴权失败，请核对 API Key 及模型访问权限。');
    }
    const data = await response.json().catch(() => null);
    if (response.status === 404 || /model.not.found|invalid.model/i.test(data?.error?.code || '')) {
      return failure('找不到模型，请核对模型名称和服务地址。');
    }
    if (!response.ok) return failure('模型服务请求失败（HTTP ' + response.status + '）。');
    if (!data?.choices?.[0]?.message) return failure('模型服务返回的响应格式无效。');
    const latencyMs = Math.round(performance.now() - start);
    return { ok: true, latencyMs, message: '连接成功，用时 ' + latencyMs + ' 毫秒。' };
  } catch {
    return failure('网络不可达或请求超时，请检查网络与服务地址。');
  }
}
