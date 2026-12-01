import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { importBook } from '../dist/library.js';
import { openContent } from '../dist/content.js';

function data(entry, text) {
  return '/* 阅读器导出 */\nwindow.__DATA__ = ' + JSON.stringify({
    book:'example', units: { [entry+'-S01']:{title:entry+' 教材',reader_document:{blocks:[
      {block_id:entry+'-block',visible_text:text}
    ]}}}, concepts:{['C-'+entry]:{name:'概念 '+entry,brief:'说明',occurrences:[{unit_id:entry+'-S01'}]}}
  })+';';
}

test('从当前书目解析 data.js，跨章节检索并返回可校验的引用', async t => {
  const dir = await mkdtemp(join(tmpdir(),'content-'));
  t.after(()=>rm(dir,{recursive:true,force:true}));
  for (const [entry,text] of [['CH01','矩阵乘法'],['CH02','第二章的行列式定义']]) {
    const root = join(dir,'render',entry);
    await mkdir(join(root,'data'),{recursive:true});
    await writeFile(join(root,'index.html'),'<body></body>');
    await writeFile(join(root,'data/data.js'),data(entry,text));
  }
  const home = join(dir,'home');
  const book = await importBook(home,join(dir,'render'));
  const open = () => openContent(home,book.id,book.latest,'CH01');
  const content = await open();
  const result = content.search('行列式')[0];
  assert.equal(result.entry,'CH02');
  assert.equal(result.blockId,'CH02-block');
  assert.deepEqual(content.resolve(result),{entry:'CH02',unitId:'CH02-S01',blockId:'CH02-block'});
  assert.deepEqual(content.resolve({conceptId:'C-CH02'}), {entry:'CH02',unitId:'CH02-S01',conceptId:'C-CH02'});
  assert.equal(content.read('CH02-S01').blocks[0].text,'第二章的行列式定义');
  assert.equal(content.read('CH02-S01').concepts[0].conceptId,'C-CH02');
  assert.throws(()=>content.resolve({blockId:'wrong'}));
  assert.throws(()=>content.resolve({entry:'CH01',unitId:'CH02-S01'}));
  assert.deepEqual(content.search('不存在'),[]);
  await assert.rejects(openContent(home,'../other',book.latest,'CH01'));
  await assert.rejects(openContent(home,book.id,book.latest,'../CH02'));
  const modified = join(home,'library/books',book.id,book.latest,'CH02/data/data.js');
  await writeFile(modified,data('CH02','新教材文段'));
  assert.equal((await open()).search('新教材文段')[0].entry,'CH02');
  await writeFile(modified, 'window.__DATA__ = {}; execute()');
  await assert.rejects(open(), /JSON/);
});
