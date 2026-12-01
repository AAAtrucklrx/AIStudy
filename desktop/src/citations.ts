import { randomBytes } from 'node:crypto';
import type { ReaderRef } from './content.js';

export type SlideRef = {uploadId:string; slidePage:number};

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
    let answer = text.replace(/\[([^\]\n]{1,160})\]\((aifs:\/\/[^\s)]*)\)/gi, (match,label,href) =>
      handles.has(href) ? match : label);
    answer = answer.replace(/【B[0-9a-f]{4}-\d+】/gi, handle=>{
      const target = targets.get(handle);
      if (!target) return '（教材出处未核实）';
      return '['+target.label+']('+target.href+')';
    });
    for (const handle of [selectionCitation,...related]) {
      const target = handle && targets.get(handle);
      if (target && !answer.includes(']('+target.href+')')) {
        answer += '\n\n['+(handle === selectionCitation ? '所选原文' : target.label)+']('+target.href+')';
      }
    }
    return answer;
  }
  return {add,finish,lookup:(handle:string)=>targets.get(handle)?.ref};
}
