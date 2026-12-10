import { randomBytes } from 'node:crypto';
import type { ReaderRef } from './content.js';

export type SlideRef = {uploadId:string; slidePage:number};

// Keep literal Markdown examples intact when expanding the model's citation handles.
function mapProse(text: string, transform: (prose:string)=>string) {
  const parts: string[] = [];
  let prose = '', fence = '';
  function flush() {
    let cursor = 0;
    for (const span of prose.matchAll(/(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)/g)) {
      parts.push(transform(prose.slice(cursor,span.index)),span[0]);
      cursor = span.index + span[0].length;
    }
    parts.push(transform(prose.slice(cursor)));
    prose = '';
  }
  for (const line of text.split(/(?<=\n)/)) {
    const body = line.replace(/^(?: {0,3}>[ \t]?)+/, '');
    const marker = /^ *(?:[-*+] |\d+[.)] )?(`{3,}|~{3,})(.*)/.exec(body);
    if (fence || marker || /^(?: {4}|\t)/.test(body)) {
      if (prose) flush();
      parts.push(line);
      if (!fence && marker) fence = marker[1];
      else if (fence && marker && marker[1].startsWith(fence) && !marker[2].trim()) fence = '';
    } else prose += line;
  }
  if (prose) flush();
  return parts.join('');
}

// Per-answer handles bind only to sources read in this conversation turn.
export function bookCitations() {
  const prefix = 'B' + randomBytes(2).toString('hex') + '-';
  const targets = new Map<string,{ref:ReaderRef|SlideRef;href:string;label:string}>();
  const handles = new Map<string,string>();
  function add(ref:ReaderRef|SlideRef) {
    let href:string, label:string;
    if ('uploadId' in ref) {
      href = 'aifs://slide/'+ref.slidePage+'?'+new URLSearchParams({upload:ref.uploadId});
      label = '课件第 '+ref.slidePage+' 页';
    } else {
      const params = new URLSearchParams({entry:ref.entry});
      if (ref.blockId) params.set('block',ref.blockId);
      const schemePath = ref.conceptId ? 'concept/'+encodeURIComponent(ref.conceptId) : 'unit/'+encodeURIComponent(ref.unitId);
      href = 'aifs://'+schemePath+'?'+params;
      label = ref.conceptId ? '教材概念' : ref.blockId ? '教材原文' : '教材单元';
    }
    const existing = handles.get(href);
    if (existing) return existing;
    const handle = '【'+prefix+(targets.size+1)+'】';
    targets.set(handle,{ref,href,label});
    handles.set(href,handle);
    return handle;
  }
  function finish(text:string,selectionCitation?:string,related:string[]=[]) {
    const rendered = new Set<string>();
    let answer = mapProse(text, prose => {
      const expanded = prose.replace(/\[([^\]\n]{1,160})\]\((aifs:\/\/[^\s)]*)\)/gi, (match,label,href) => {
        if (!handles.has(href)) return label;
        rendered.add(href);
        return match;
      });
      return expanded.replace(/【B[0-9a-f]{4}-\d+】/gi, handle=>{
        const target = targets.get(handle);
        if (!target) return '（教材出处未核实）';
        rendered.add(target.href);
        return '['+target.label+']('+target.href+')';
      });
    });
    for (const handle of [selectionCitation,...related]) {
      const target = handle && targets.get(handle);
      if (target && !rendered.has(target.href)) {
        answer += '\n\n['+(handle === selectionCitation ? '所选原文' : target.label)+']('+target.href+')';
        rendered.add(target.href);
      }
    }
    return answer;
  }
  function finishAnswer(text:string, selectionCitation?:string, related:string[] = []) {
    return {content:finish(text,selectionCitation,related), citations:[...handles.keys()]};
  }
  return {add,finish,finishAnswer,lookup:(handle:string)=>targets.get(handle)?.ref};
}
