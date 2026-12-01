import { createHash } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { listBooks, parseReaderData } from './library.js';

export type ReaderRef = { entry: string; unitId: string; blockId?: string; conceptId?: string };
type Passage = ReaderRef & { title: string; text: string };
type Unit = ReaderRef & { title:string; blocks:Passage[]; concepts:Passage[] };
type Concept = { name?: string; brief?: string; explanation?: string; occurrences?: {unit_id:string}[] };
const cache = new Map<string, {hash:string; units:Unit[]}>();

async function load(file: string, bookId: string, entry: string) {
  if (await realpath(file) !== file) throw Error('教材数据路径无效');
  const bytes = await readFile(file);
  const hash = createHash('sha256').update(bytes).digest('hex');
  const prev = cache.get(file);
  if (prev?.hash === hash) return prev.units;
  const data = parseReaderData(bytes.toString('utf8'));
  if (data.book !== bookId) throw Error('教材数据与书库标识不匹配');
  const concepts = Object.entries(data.concepts ?? {}) as [string, Concept][];
  const units:Unit[] = Object.entries(data.units).map(([unitId, unit]) => {
    const title = unit.title || unitId;
    const ref = { entry, unitId, title };
    const blocks: Passage[] = [];
    for (const block of unit.reader_document?.blocks ?? []) {
      const text = block.visible_text || block.markdown || block.raw_text;
      if (text && block.block_id) blocks.push({ ...ref, blockId:block.block_id, text });
    }
    if (!unit.reader_document) {
      const legacy = unit as { body_markdown?:string; one_line?:string; explanation?:string };
      for (const text of [legacy.one_line, legacy.body_markdown || legacy.explanation]) {
        if (typeof text === 'string' && text) blocks.push({ ...ref, text });
      }
    }
    return { ...ref, blocks, concepts:concepts.filter(([, c])=>c?.occurrences?.some(o=>o.unit_id === unitId))
      .map(([conceptId,c])=>({ ...ref, conceptId, title:c.name || conceptId, text:c.brief || c.explanation || '' })) };
  });
  cache.set(file, { hash, units });
  return units;
}

export async function openContent(userData:string, bookId:string, version:string, entry:string) {
  const book = (await listBooks(userData)).find(b=>b.id === bookId);
  const edition = book?.versions.find(v=>v.id === version);
  if (!edition?.entries.some(e=>e.key === entry)) throw Error('书库内找不到所选教材、版本或章节');
  const booksDir = await realpath(resolve(userData,'library/books'));
  const entries = [...edition.entries].sort((a,b)=>Number(b.key === entry) - Number(a.key === entry));
  const units: Unit[] = [];
  for (const row of entries) {
    if (![bookId,version,row.key].every(part=>/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(part)) ||
        row.path !== [version,row.key,'index.html'].join('/')) throw Error('书库中的章节路径无效');
    units.push(...await load(join(booksDir,bookId,version,row.key,'data/data.js'),bookId,row.key));
  }

  return {
    read(unitId:string) {
      const unit = units.find(u => u.unitId === unitId);
      if (!unit) throw Error('本书没有单元：' + unitId);
      return unit;
    },
    search(query:string): Passage[] {
      const term = query.trim().toLocaleLowerCase();
      if (!term) throw Error('请填写教材检索词');
      const hits:Passage[] = [];
      const seen = new Set<string>();
      for (const unit of units) {
        if (seen.has(unit.unitId)) continue;
        seen.add(unit.unitId);
        const rows:Passage[] = [...unit.concepts,...unit.blocks];
        if (unit.title.toLocaleLowerCase().includes(term)) {
          rows.unshift({ entry:unit.entry,unitId:unit.unitId,title:unit.title,text:unit.title });
        }
        for (const row of rows) {
          const index = row.text.toLocaleLowerCase().indexOf(term);
          if (index < 0 && !(row.conceptId && row.title.toLocaleLowerCase().includes(term))) continue;
          const start = Math.max(0,index - 60);
          hits.push({...row,text:row.text.slice(start,start + 240)});
          if (hits.length === 16) return hits;
        }
      }
      return hits;
    },
    resolve(target:Partial<ReaderRef>):ReaderRef {
      if (!target.unitId && !target.blockId && !target.conceptId) throw Error('请指定教材单元、正文块或概念');
      for (const u of units) {
        if ((target.entry && target.entry !== u.entry) || (target.unitId && target.unitId !== u.unitId)) continue;
        if (target.blockId && !u.blocks.some(b=>b.blockId === target.blockId)) continue;
        if (target.conceptId && !u.concepts.some(c=>c.conceptId === target.conceptId)) continue;
        return {entry:u.entry,unitId:u.unitId,...(target.blockId && {blockId:target.blockId}),
          ...(target.conceptId && {conceptId:target.conceptId})};
      }
      throw Error('本书中找不到引用的教材位置');
    }
  };
}
