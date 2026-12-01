import { createHash, randomUUID } from 'node:crypto';
import { lstat, mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { basename, dirname, extname, join, posix, sep } from 'node:path';
import { Writable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath } from 'node:url';
import { createCanvas } from '@napi-rs/canvas';
import JSZip from 'jszip';
import { XMLParser } from 'fast-xml-parser';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { listBooks, withLibraryWrite } from './library.js';

export interface SlideDeck { id:string; name:string; kind:'pptx'|'pdf'; pages:number }
export interface SlidePage { uploadId:string; page:number; title:string; text:string; notes:string; images:string[]; imageOnly:boolean }
const hash = (b:Buffer)=>createHash('sha256').update(b).digest('hex');
const pdfRoot = dirname(fileURLToPath(import.meta.resolve('pdfjs-dist/package.json')));
function pdfTask(bytes:Buffer) {
  return getDocument({data:Uint8Array.from(bytes),useSystemFonts:true,cMapPacked:true,
    cMapUrl:join(pdfRoot,'cmaps')+sep,standardFontDataUrl:join(pdfRoot,'standard_fonts')+sep,
    wasmUrl:join(pdfRoot,'wasm')+sep,iccUrl:join(pdfRoot,'iccs')+sep});
}

async function uploads(userData:string,bookId:string) {
  if (!(await listBooks(userData)).some(b=>b.id===bookId) || !/^[\w.-]+$/.test(bookId) || ['.','..'].includes(bookId)) {
    throw Error('找不到课件所属的教材');
  }
  const root = join(await realpath(userData),'workspaces',bookId,'uploads');
  await mkdir(root,{recursive:true});
  if (await realpath(root) !== root) throw Error('课件沙盒路径无效');
  return root;
}
async function localBytes(file:string) {
  if (await realpath(file) !== file || !(await lstat(file)).isFile()) throw Error('课件文件路径无效');
  return readFile(file);
}
async function deckAt(root:string,id:string):Promise<SlideDeck> {
  if (!/^[a-f0-9]{64}$/.test(id)) throw Error('课件编号无效');
  const d = JSON.parse((await localBytes(join(root,id,'deck.json'))).toString());
  if (d.id !== id || !['pdf','pptx'].includes(d.kind) || typeof d.name !== 'string' || !Number.isInteger(d.pages) || d.pages < 1) {
    throw Error('课件清单已损坏，请重新导入');
  }
  return {id,kind:d.kind,name:d.name,pages:d.pages};
}
async function original(root:string,deck:SlideDeck) {
  const bytes = await localBytes(join(root,deck.id,'source.'+deck.kind));
  if (hash(bytes) !== deck.id) throw Error('课件文件内容校验失败');
  return bytes;
}

// OOXML stores page order and image/notes ownership in relationship parts.
const parser = new XMLParser({preserveOrder:true,ignoreAttributes:false,attributeNamePrefix:'',parseTagValue:false,trimValues:false});
type XmlNode = Record<string,unknown>;
type Element = {attrs:Record<string,string>;children:XmlNode[]};
function elements(nodes:XmlNode[], local:string):Element[] {
  const found:Element[] = [];
  for (const node of nodes) {
    for (const [tag, children] of Object.entries(node)) {
      if (!Array.isArray(children)) continue;
      if (tag.split(':').at(-1)===local) found.push({attrs:(node[':@'] ?? {}) as Record<string,string>,children});
      else found.push(...elements(children,local));
    }
  }
  return found;
}
async function zipBytes(zip:JSZip,file:string,limit:number) {
  const entry = zip.file(file);
  if (!entry) throw Error('课件缺少内部文件：'+file);
  const chunks:Buffer[] = [];
  let size=0;
  await pipeline(entry.nodeStream(),new Writable({write(chunk:Buffer,_encoding,next) {
    size+=chunk.length;
    if (size>limit) return next(Error('课件内的单个资源过大：'+file));
    chunks.push(chunk);
    next();
  }}));
  return Buffer.concat(chunks,size);
}
async function xml(zip:JSZip,file:string):Promise<XmlNode[]> {
  const data=(await zipBytes(zip,file,32*1024**2)).toString('utf8');
  if (/<!DOCTYPE/i.test(data)) throw Error('不支持包含自定义实体声明的课件 XML');
  return parser.parse(data);
}
async function relations(zip:JSZip,part:string) {
  const file=posix.join(posix.dirname(part),'_rels',posix.basename(part)+'.rels');
  const res=new Map<string,{type:string;part:string}>();
  if (!zip.file(file)) return res;
  for (const {attrs} of elements(await xml(zip,file),'Relationship')) {
    if (attrs.TargetMode==='External') continue;
    const target=decodeURIComponent(attrs.Target ?? '');
    const resolved=posix.normalize(target.startsWith('/') ? target.slice(1) : posix.join(posix.dirname(part),target));
    if (!target || resolved.startsWith('../') || resolved.includes('\\')) throw Error('课件资源路径无效');
    res.set(attrs.Id,{type:attrs.Type?.split('/').at(-1) ?? '',part:resolved});
  }
  return res;
}
async function ppt(bytes:Buffer) {
  const zip=await JSZip.loadAsync(bytes);
  const part='ppt/presentation.xml',rels=await relations(zip,part);
  const order=elements(await xml(zip,part),'sldId').map(({attrs})=>{
    const rel=rels.get(attrs['r:id']);
    if (rel?.type!=='slide' || !zip.file(rel.part)) throw Error('课件幻灯片顺序引用无效');
    return rel.part;
  });
  if (!order.length) throw Error('演示文稿没有幻灯片');
  return {zip,order};
}

export function importSlides(userData:string,bookId:string,source:string):Promise<SlideDeck> {
  return withLibraryWrite(() => storeSlides(userData, bookId, source));
}
async function storeSlides(userData:string,bookId:string,source:string):Promise<SlideDeck> {
  const root=await uploads(userData,bookId);
  const ext=extname(source).toLowerCase();
  if (ext!=='.pdf' && ext!=='.pptx') throw Error('请选择 .pptx 或 .pdf 课件');
  if (!(await lstat(source)).isFile()) throw Error('请选择普通课件文件');
  const bytes=await readFile(source), id=hash(bytes), kind=ext==='.pdf'?'pdf':'pptx';
  let pages:number;
  if (kind==='pdf') {
    const task=pdfTask(bytes);
    try { pages=(await task.promise).numPages; } finally { await task.destroy(); }
  } else pages=(await ppt(bytes)).order.length;
  const deck:SlideDeck={id,kind,name:basename(source),pages};
  const stage=await mkdtemp(join(root,'.import-'));
  try {
    await writeFile(join(stage,'source'+ext),bytes);
    await writeFile(join(stage,'deck.json'),JSON.stringify(deck));
    try { await rename(stage,join(root,id)); } catch(e) {
      if (!['EEXIST','ENOTEMPTY','EPERM'].includes((e as NodeJS.ErrnoException).code || '')) throw e;
      const existing=await deckAt(root,id);
      await original(root,existing);
      return existing;
    }
    return deck;
  } finally { await rm(stage,{recursive:true,force:true}); }
}
export function listSlides(userData:string,bookId:string) {
  return withLibraryWrite(async () => {
    const root=await uploads(userData,bookId);
    return Promise.all((await readdir(root)).filter(id=>!id.startsWith('.')).sort().map(id=>deckAt(root,id)));
  });
}

function paragraphs(nodes:XmlNode[]) {
  return elements(nodes,'p').map(p=>elements(p.children,'t').map(t=>t.children.map(n=>n['#text'] ?? '').join('')).join('')).filter(Boolean);
}
type Asset={ext:string;bytes:Buffer};
async function pptPage(bytes:Buffer,page:number) {
  const {zip,order}=await ppt(bytes);
  const part=order[page-1], nodes=await xml(zip,part), rels=await relations(zip,part);
  let title='', notes='';
  const body:string[]=[];
  for (const shape of elements(nodes,'sp')) {
    const lines=paragraphs(shape.children), type=elements(shape.children,'ph')[0]?.attrs.type;
    if (type==='title' || type==='ctrTitle') title=lines.join(' ');
    else if (!['ftr','dt','sldNum'].includes(type)) body.push(...lines);
  }
  for (const table of elements(nodes,'tbl')) body.push(...paragraphs(table.children));
  const noteRef=[...rels.values()].find(r=>r.type==='notesSlide');
  if (noteRef) {
    notes=elements(await xml(zip,noteRef.part),'sp')
      .filter(s=>!['sldImg','sldNum','hdr','ftr','dt'].includes(elements(s.children,'ph')[0]?.attrs.type))
      .flatMap(s=>paragraphs(s.children)).join('\n');
  }
  const assets:Asset[]=[];
  const seen=new Set<string>();
  for (const {attrs} of elements(nodes,'blip')) {
    const image=rels.get(attrs['r:embed']);
    if (!image || image.type!=='image' || seen.has(image.part)) continue;
    seen.add(image.part);
    const ext=extname(image.part).slice(1).toLowerCase();
    if (!/^[a-z0-9]{1,8}$/.test(ext)) throw Error('不支持的课件图片文件名');
    assets.push({ext,bytes:await zipBytes(zip,image.part,64*1024**2)});
  }
  return {title,text:body.join('\n'),notes,assets};
}
async function pdfPage(bytes:Buffer,page:number,preview:boolean) {
  const task=pdfTask(bytes);
  try {
    const pdf=await task.promise, slide=await pdf.getPage(page);
    const content=await slide.getTextContent();
    const text=content.items.flatMap(item=>'str' in item?[item.str+(item.hasEOL?'\n':' ')]:[]).join('').trim();
    const size=slide.getViewport({scale:1});
    const viewport=slide.getViewport({scale:(preview?2000:900)/Math.max(size.width,size.height)});
    const canvas=createCanvas(Math.ceil(viewport.width),Math.ceil(viewport.height));
    await slide.render({canvas:canvas as unknown as HTMLCanvasElement,viewport}).promise;
    return {title:'',text,notes:'',assets:[{ext:'png',bytes:canvas.toBuffer('image/png')}]};
  } finally { await task.destroy(); }
}

const pagesCache=new Map<string,{data:SlidePage;digests:string[]}>();
async function loadPage(userData:string,bookId:string,id:string,page:number,preview:boolean) {
  const root=await uploads(userData,bookId), deck=await deckAt(root,id);
  if (!Number.isInteger(page) || page<1 || page>deck.pages) throw Error('课件页码超出范围');
  const bytes=await original(root,deck);
  const folder=join(root,id), key=join(folder,(preview && deck.kind==='pdf'?'view-':'page-')+page);
  const cached=pagesCache.get(key);
  if (cached) {
    const valid=await Promise.all(cached.data.images.map(async(file,index)=>{
      try { return hash(await localBytes(file))===cached.digests[index]; }
      catch(e) { if ((e as NodeJS.ErrnoException).code==='ENOENT') return false; throw e; }
    }));
    if (valid.every(Boolean)) return cached.data;
  }
  const result=deck.kind==='pdf'?await pdfPage(bytes,page,preview):await pptPage(bytes,page);
  const images:string[]=[], digests:string[]=[];
  for (const a of result.assets) {
    const digest=hash(a.bytes);
    const file=join(folder,digest+'.'+a.ext), temp=join(folder,'.'+randomUUID());
    try { await writeFile(temp,a.bytes); await rename(temp,file); }
    finally { await rm(temp,{force:true}); }
    images.push(file); digests.push(digest);
  }
  const {title,text,notes}=result;
  const data={uploadId:id,page,title,text,notes,images,imageOnly:images.length>0 && (title+text).replace(/\s/g,'').length<12};
  if (pagesCache.size>=64) pagesCache.delete(pagesCache.keys().next().value!);
  pagesCache.set(key,{data,digests});
  return data;
}
export const inspectSlidePage=(userData:string,bookId:string,id:string,page:number)=>withLibraryWrite(()=>loadPage(userData,bookId,id,page,false));
export function pagePreview(userData:string,bookId:string,id:string,page:number) {
  return withLibraryWrite(()=>previewData(userData,bookId,id,page));
}
async function previewData(userData:string,bookId:string,id:string,page:number) {
  const data=await loadPage(userData,bookId,id,page,true);
  const mime:Record<string,string>={png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',svg:'image/svg+xml',webp:'image/webp',gif:'image/gif',bmp:'image/bmp',avif:'image/avif'};
  const images = [];
  for (const file of data.images) {
    const type=mime[extname(file).slice(1)];
    if (!type) throw Error('当前无法预览课件内的 '+extname(file)+' 图片，请导出为 PDF 查看该页。');
    images.push('data:'+type+';base64,'+(await localBytes(file)).toString('base64'));
  }
  return {...data,images};
}
