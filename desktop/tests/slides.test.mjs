import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { importBook } from '../dist/library.js';
import { importSlides, listSlides, inspectSlidePage, pagePreview } from '../dist/slides.js';

const fixture = name => fileURLToPath(new URL('./fixtures/'+name,import.meta.url));
async function home(t) {
  const root = await mkdtemp(join(tmpdir(),'aifs-slides-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  for(const id of ['study','other']) {
    const dir=join(root,id);
    await mkdir(join(dir,'data'),{recursive:true});
    await writeFile(join(dir,'index.html'),'<html></html>');
    await writeFile(join(dir,'data/data.js'),'window.__DATA__ = '+JSON.stringify({book:id,units:{}})+';');
    await importBook(root,dir);
  }
  return root;
}

test('PPTX 按演示顺序保留标题、正文、备注和页内图，按书隔离',async t=>{
  const dir=await home(t);
  const book=await importSlides(dir,'study',fixture('comparison.pptx'));
  assert.equal(book.pages,2);
  assert.deepEqual(await importSlides(dir,'study',fixture('comparison.pptx')),book);
  assert.deepEqual(await listSlides(dir,'study'),[book]);
  assert.deepEqual(await listSlides(dir,'other'),[]);
  await assert.rejects(inspectSlidePage(dir,'other',book.id,1));
  await assert.rejects(listSlides(dir,'../study'));
  await assert.rejects(importSlides(dir,'missing',fixture('comparison.pptx')));
  await assert.rejects(inspectSlidePage(dir,'study',book.id,9));
  const page=await inspectSlidePage(dir,'study',book.id,1);
  assert.equal(page.title,'向量的线性运算');
  assert.match(page.text,/平行四边形/);
  assert.match(page.notes,/绘制两个向量/);
  assert.equal(page.images.length,1);
  assert.equal(page.imageOnly,false);
  assert.match(page.images[0],/workspaces/);
  assert.equal((await readFile(page.images[0])).subarray(1,4).toString(),'PNG');
  await writeFile(page.images[0],'tampered');
  const preview=await pagePreview(dir,'study',book.id,1);
  assert.match(preview.images[0],/^data:image\/png;base64,iVBOR/);
  assert.equal((await inspectSlidePage(dir,'study',book.id,2)).imageOnly,true);
});

test('PDF 可导出原文与纯图页，高清预览和缩略图都可解码且尺寸不同',async t=>{
  const dir=await home(t);
  const deck=await importSlides(dir,'study',fixture('handout.pdf'));
  assert.equal(deck.pages,2);
  const p1=await inspectSlidePage(dir,'study',deck.id,1);
  assert.match(p1.text,/horizontal and vertical/);
  const thumb=await inspectSlidePage(dir,'study',deck.id,2);
  assert.equal(thumb.imageOnly,true);
  const small=await readFile(thumb.images[0]);
  const view=await pagePreview(dir,'study',deck.id,2);
  const large=Buffer.from(view.images[0].split(',')[1],'base64');
  assert.equal(large.subarray(1,4).toString(),'PNG');
  assert.ok(large.readUInt32BE(16)>small.readUInt32BE(16));
  const source=join(dir,'workspaces','study','uploads',deck.id,'source.pdf');
  await writeFile(source,'tampered');
  await assert.rejects(inspectSlidePage(dir,'study',deck.id,1),/校验/);
});
