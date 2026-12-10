import test from 'node:test';
import assert from 'node:assert/strict';
import { bookCitations } from '../dist/citations.js';

test('回答将本次读取的短标记绑定到真实教材块，去除错章与未读链接', () => {
  const citations=bookCitations();
  const block={entry:'CH01',unitId:'CH01-S03',blockId:'sha256:abc'};
  const token=citations.add(block), url='aifs://unit/CH01-S03?entry=CH01&block=sha256%3Aabc';
  assert.equal(citations.add(block),token);
  assert.deepEqual(citations.lookup(token),block);
  const output=citations.finish('解释。'+token+' [错误](aifs://unit/CH01-S03?entry=CH01-S03&block=sha256%3Aabc) [编造](aifs://unit/x?entry=y)');
  assert.equal(output,'解释。[教材原文]('+url+') 错误 编造');
  assert.equal(citations.finish('已解释。',token),'已解释。\n\n[所选原文]('+url+')');
  assert.equal(citations.finish('已解释。'+token,token).split(url).length-1,1);
  assert.equal(citations.finish('[实际已读]('+url+')'),'[实际已读]('+url+')');
  assert.equal(citations.finish('引用【Bffff-999】。'),'引用（教材出处未核实）。');
});

test('literal examples remain unchanged and cannot suppress a required reading citation', () => {
  const citations = bookCitations();
  const ref = citations.add({entry:'CH01',unitId:'U1'});
  const href = 'aifs://unit/U1?entry=CH01';
  const literal = '    [示例]('+href+')\n\n~~~markdown\n'+ref+'\n~~~\n\n`'+ref+'`';
  assert.equal(citations.finish(literal,ref), literal+'\n\n[所选原文]('+href+')');
});
