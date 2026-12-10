import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { runInNewContext } from 'node:vm';
import katex from 'katex';
import { markdownHTML } from '../dist/ui/markdown.js';
import { citationCommand } from '../dist/ui/citation.js';

const vendor = {};
runInNewContext(await readFile(new URL('../dist/ui/marked.min.js', import.meta.url), 'utf8'), vendor);
const render = source => markdownHTML(source, vendor.marked, katex);

test('answers render ordered and unordered lists, block quotes, tables and literal fenced code', () => {
  const html = render(['### 标题', '', '1. 第一项', '2. 第二项', '', '- 重点', '', '> 引用', '',
    '| 教材 | 课件 |', '| --- | --- |', '| 甲 | 乙 |', '',
    '```js', '  const x = \'<span>$literal$</span>\';', '```',
    '', '行内 \\(x+1\\) 和块级公式', '', '\\[', 'x^2', '\\]'].join('\n'));
  for (const tag of ['h3','ol','ul','blockquote','table','thead','tbody','pre','code']) {
    assert.match(html,new RegExp('<'+tag+'(?:>| )'));
  }
  assert.match(html,/data-copy-code/);
  assert.match(html,/  const x = .*&lt;span&gt;\$literal\$&lt;\/span&gt;/);
  assert.match(html,/class="katex-display"/);
  assert.equal((html.match(/class="katex"/g)||[]).length,2);
});

test('citation buttons accept textbook and slide targets, leaving unsupported links as labels', () => {
  const raw = '[正文](aifs://unit/%E5%90%91%E9%87%8F?entry=CH02&block=sha256%3Aa)';
  const html = render(raw + ' [课件](aifs://slide/2?upload=deck)' +
    ' [错误页](aifs://slide/0) [外部](https://example.invalid) <button>文字</button>');
  assert.equal((html.match(/data-citation=/g)||[]).length,2);
  assert.match(html,/entry=CH02&amp;block=sha256%3Aa/);
  assert.match(html,/&lt;button&gt;文字&lt;\/button&gt;/);
  assert.deepEqual(citationCommand('aifs://unit/%E5%90%91%E9%87%8F?entry=CH02&block=sha256%3Aa'),
    {unitId:'向量',blockId:'sha256:a',entry:'CH02'});
  assert.deepEqual(citationCommand('aifs://concept/%CE%B1?entry=CH02'),{conceptId:'α',entry:'CH02'});
  assert.deepEqual(citationCommand('aifs://slide/2?upload=deck'),{slidePage:2,uploadId:'deck'});
  for (const href of ['aifs://slide/0','aifs://slide/999999999999999999999','aifs://unit/','aifs://book/x','https://example.invalid']) {
    assert.throws(() => citationCommand(href));
  }
});

test('an escaped dollar in a LaTeX formula stays inside the inline math token', () => {
  const html = render(String.raw`价格 $\text{\$5} + 2$。`);
  assert.match(html,/annotation encoding="application\/x-tex">\\text\{\\\$5\} \+ 2<\/annotation>/);
  assert.doesNotMatch(html,/katex-error/);
});

test('the same confirmed hrefs govern AI answer, history and board-card Markdown', async () => {
  const {bookCitations} = await import('../dist/citations.js');
  const citations = bookCitations(), handle = citations.add({entry:'CH01',unitId:'U1',blockId:'b1'});
  const allowed = 'aifs://unit/U1?entry=CH01&block=b1', unconfirmed = 'aifs://unit/U2?entry=CH01';
  const example = '[语法示例]('+unconfirmed+')';
  const text = [handle,'','[已读][first] [未读][second]', '', '<'+unconfirmed+'>',
    '', '[first]: '+allowed, '[second]: '+unconfirmed,'','```md',example,'```'].join('\n');
  const answer = citations.finishAnswer(text);
  assert.deepEqual(answer.citations,[allowed]);
  assert.ok(answer.content.includes('```md\n'+example+'\n```'));
  const {content,citations:stored} = JSON.parse(JSON.stringify(answer));
  const html = markdownHTML(content,vendor.marked,katex,stored);
  assert.equal((html.match(/data-citation=/g)||[]).length,2);
  assert.doesNotMatch(html,/data-citation="aifs:\/\/unit\/U2/);
  assert.match(html,/未读/);
  assert.match(html,/<pre><code>\[语法示例\]/);
  assert.doesNotMatch(markdownHTML(content,vendor.marked,katex,[]),/data-citation=/);
  assert.match(render('[笔记链接][place]\n\n[place]: '+unconfirmed),/data-citation=/);
});
