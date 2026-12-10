export type Command = { entry?: string; unitId?: string; blockId?: string; conceptId?: string; slidePage?: number; uploadId?: string };

export function citationCommand(href: string): Command {
  const url = new URL(href);
  if (url.protocol !== 'aifs:' || url.username || url.password || url.port || url.hash) {
    throw new Error('教材引用地址无效。');
  }
  const id = decodeURIComponent(url.pathname.slice(1));
  if (!id) throw new Error('引用中缺少定位目标。');
  const entry = url.searchParams.get('entry') || undefined;
  if (url.hostname === 'unit') return { unitId:id, blockId:url.searchParams.get('block') || undefined, entry };
  if (url.hostname === 'concept') return { conceptId:id, entry };
  if (url.hostname === 'slide' && /^\d+$/.test(id)) {
    const page = Number(id);
    if (Number.isSafeInteger(page) && page > 0) return { slidePage:page, uploadId:url.searchParams.get('upload') || undefined };
  }
  throw new Error('无法识别这条引用。');
}
