const {test} = require('node:test');
const assert = require('node:assert/strict');
const {JSDOM} = require('jsdom');
const marked = require('../../blocks/render/vendor/marked.min.js');
const {createRenderer} = require('../../blocks/render/assets/render-core.js');

function renderQuestions(questions, checks = []) {
  const blocks = questions.flatMap((fields, position) => fields.map(([path, text], index) => ({
    group: 'learning_checks', owner_id: 'Q', json_pointer: '/learning_checks/' + position + '/' + path,
    markdown: text, raw_text: text, field_label: '自测', collapsed: true,
    anchor: 'reader-q', block_id: 'field-' + position + '-' + index
  })));
  return createRenderer({marked}).readerDocumentHtml({
    schema_version: 'ReaderDocumentV1', blocks, learning_checks: checks
  }, 'body');
}

test('manual questions keep answers and feedback folded and offer independently selectable options', t => {
  const fields = [['statement', '选择一个方向'], ['input_spec/options/0/label', '同向'],
    ['input_spec/options/1/label', '反向'], ['answer', 'B。方向反转'], ['feedback/incorrect', '检查负号']];
  const other = [['prompt', '下一题'], ['options/0', '是'], ['options/1', '否'], ['answer', 'A。成立']];
  const dom = new JSDOM(renderQuestions([fields, other]));
  t.after(() => dom.window.close());
  const [first, second] = dom.window.document.querySelectorAll('[data-reader-group="learning_checks"]');
  const radios = first.querySelectorAll('input[type=radio]');
  assert.equal(radios.length, 2);
  assert.doesNotMatch(first.textContent, /暂不支持自动评分/);
  first.querySelector('summary').click();
  const answer = first.querySelector('[data-reader-pointer$="/answer"]').closest('details');
  assert.notEqual(answer, first);
  assert.equal(answer.open, false);
  assert.ok(answer.querySelector('[data-reader-pointer$="/feedback/incorrect"]'));
  assert.match(answer.querySelector('summary').textContent, /查看答案与解析/);
  for (const [i, letter] of ['A.', 'B.'].entries()) {
    const label = radios[i].labels[0];
    assert.ok(label.textContent.includes(letter));
    label.click();
    assert.ok(radios[i].checked);
  }
  assert.equal(radios[0].checked, false);
  second.querySelector('summary').click();
  second.querySelector('input').click();
  assert.ok(radios[1].checked);
  assert.equal(answer.open, false);
  answer.querySelector('summary').click();
  assert.equal(answer.open, true);
  assert.match(answer.textContent, /B。方向反转/);
});

test('graded choices keep authored values, explicit letters, and the attempt-before-solution flow', t => {
  const fields = [['statement', '选择一个方向'], ['input_spec/options/0/label', 'A. 同向'],
    ['input_spec/options/1/label', '反向'], ['answer', 'B。方向反转']];
  const check = {id:'Q', kind:'choice', input_spec:{options:[{id:'forward'},{id:'reverse'}]},
    scoring:{accepted_inputs:['reverse']}, misconception_feedback:[]};
  const dom = new JSDOM(renderQuestions([fields], [check]));
  t.after(() => dom.window.close());
  const d = dom.window.document, [a,b] = d.querySelectorAll('[data-check-input]');
  assert.equal(a.value, 'forward');
  assert.equal(b.value, 'reverse');
  assert.equal(a.labels[0].textContent.match(/A\./g).length, 1);
  assert.match(b.labels[0].textContent, /B\./);
  b.labels[0].click();
  assert.equal(b.checked, true);
  assert.equal(createRenderer({marked}).gradeLearningCheck(check, b.value).status, 'correct');
  assert.ok(d.querySelector('[data-check-solution]').hidden);
});

test('unresolved reader and legacy markers keep their display text, math and adjacent resolved links', t => {
  const text = '详见[[CONCEPT:CH05|第五章线性空间]]、[[EXPLAIN:F|关于 $x$ 的解释]]和[[NOTE:N|<备注>]]。';
  const anchor = 'reader-' + 'a'.repeat(20), markdown = text + ' [已知概念](#' + anchor + ')';
  const renderer = createRenderer({marked, katex:{renderToString:expr=>'<i>' + expr + '</i>'}, concepts:{C:{name:'已知概念'}}});
  const block = {group:'body_markdown', owner_id:'U', json_pointer:'/body_markdown', markdown, raw_text:markdown,
    field_label:'正文', block_id:'B', anchor:'reader-body'};
  const v4 = renderer.readerDocumentHtml({schema_version:'ReaderDocumentV1',blocks:[block]}, 'body');
  renderer.beginUnit({notes:{},explain:{}});
  const legacy = renderer.renderMarkdown(text + ' [[CONCEPT:C|已知概念]]');
  for (const html of [v4,legacy]) {
    const dom = new JSDOM(html);
    t.after(() => dom.window.close());
    const body = dom.window.document.body;
    assert.doesNotMatch(body.textContent, /\[\[|\]\]|CH05/);
    assert.match(body.textContent, /第五章线性空间、关于 x 的解释和<备注>/);
    assert.equal(body.querySelectorAll('a').length, 1);
    assert.equal(body.querySelector('a').textContent, '已知概念');
    assert.match(body.innerHTML, /<i>x<\/i>/);
  }
});

test('a partial scoring projection leaves all options and explanations available for manual comparison', t => {
  const fields = [['statement','选择'], ['input_spec/options/0/label','第一项'], ['input_spec/options/1/label','第二项'],
    ['answer','第二项'], ['misconception_feedback/0/feedback','检查方向']];
  const check = {id:'Q',kind:'choice',scoring:{accepted_inputs:['yes']},
    input_spec:{options:[{id:'no'},{id:'yes'}]},misconception_feedback:[{id:'M',inputs:['no']}]};
  for (const incomplete of [{input_spec:{options:[{id:'no'}]}}, {misconception_feedback:[]}, {misconception_feedback:undefined}]) {
    const dom = new JSDOM(renderQuestions([fields], [{...check,...incomplete}]));
    t.after(() => dom.window.close());
    const d = dom.window.document;
    assert.equal(d.querySelector('[data-check-config]'), null);
    assert.equal(d.querySelectorAll('input[type=radio]').length, 2);
    const solution = d.querySelector('[data-check-solution]');
    assert.equal(solution.open, false);
    assert.match(solution.textContent, /第二项.*检查方向/s);
  }
});

test('an unresolved marker in a table stays in its cell and preserves literal code', () => {
  const markdown = '| 一 | 二 |\n|---|---|\n| [[NOTE:N|补充说明]] | `[[NOTE:N\\|示例]]` |';
  const block = {group:'body_markdown',owner_id:'U',json_pointer:'/body_markdown',markdown,raw_text:markdown,block_id:'B',anchor:'B'};
  const html = createRenderer({marked}).readerDocumentHtml({schema_version:'ReaderDocumentV1',blocks:[block]},'body');
  const dom = new JSDOM(html);
  try {
    assert.deepEqual(Array.from(dom.window.document.querySelectorAll('td'), el => el.textContent), ['补充说明', '[[NOTE:N|示例]]']);
  } finally { dom.window.close(); }
});
