import { starryBase } from './settings.js';

interface Feedback {
  book_id: string; version: string; entry: string; unit_id: string;
  block_id: string; selected_text: string; note: string;
}

export async function submitFeedback(input: Feedback, clientVersion: string, base = starryBase()) {
  const { book_id, version, entry, unit_id, block_id, selected_text, note } = input;
  const response = await fetch(base + '/api/feedback', {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(12000),
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ book_id, version, entry, unit_id, block_id, selected_text, note, client_version: clientVersion })
  }).catch(() => { throw new Error('无法连接 Starry，请检查网络后重试。'); });
  if (!response.ok) {
    await response.body?.cancel();
    if (response.status === 429) throw new Error('提交过于频繁，请稍后再试。');
    if (response.status === 422) throw new Error('反馈格式或长度不符合要求。');
    throw new Error('提交反馈失败（HTTP ' + response.status + '）。');
  }
  const result = await response.json();
  if (!Number.isSafeInteger(result?.id)) throw new Error('Starry 未返回反馈编号。');
  return result.id as number;
}
