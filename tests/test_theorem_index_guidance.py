"""Existing content calls carry theorem reuse guidance; no live model is used."""
from copy import deepcopy
import json

import pytest

from aiforstudy.blocks.content.content_contracts import ExampleV4, ExplainableV4
from aiforstudy.blocks.content.content_policy import load_content_policy
from aiforstudy.blocks.content.prompt import build_content_messages
from aiforstudy.blocks.content.review import review_content
from aiforstudy.blocks.content.source_context import reference_catalog_from_context
from aiforstudy.core.review_mode import review_override
from support.content_case import teaching_case
from test_balanced_content_review import Client


@pytest.mark.parametrize('mode', [True, False])
@pytest.mark.parametrize('role', ['author', 'repair', 'reviewer'])
def test_actual_messages_carry_theorem_mainline_and_reuse_rules(mode, role):
    content, source = teaching_case()
    prior = [{'id': 'C-PREVIOUS', 'name': '非零复数的倒数', 'introduced_in': 'PREVIOUS',
              'summary': '若 z 是非零复数，则 z 存在唯一乘法逆元。'}]
    source['reference_catalog'] = reference_catalog_from_context(source, prior).as_dict()
    request = source if role == 'author' else {'source_context': source, 'content': content}
    before = deepcopy(request)
    with review_override(mode):
        messages = build_content_messages(role, request, load_content_policy())
    payload = json.loads(messages[1]['content'])
    frozen = payload['frozen_context']
    source_view = frozen if role == 'author' else frozen['source_context']
    [entry] = source_view['reference_catalog']['entries']
    assert (entry['id'], entry['markdown']) == ('C-PREVIOUS', prior[0]['summary'])
    assert request == before
    system = messages[0]['content']
    for required in ('kind=theorem', '完整条件与结论', '完整证明', '[[EXPLAIN:本定理解释ID|定理名称]]',
                     '证明默认折叠', '[[CONCEPT:真实ID|定理名称]]', '核心定义和必要条件'):
        assert required in system, (mode, role, required)


@pytest.mark.parametrize('mode', [True, False])
@pytest.mark.parametrize('role', ['author', 'repair'])
def test_actual_author_and_repair_payloads_show_one_existing_theorem_object(mode, role):
    _, source = teaching_case()
    with review_override(mode):
        payload = json.loads(build_content_messages(role, source, load_content_policy())[1]['content'])
    example = payload['theorem_index_example']
    content = example['content']
    theorem = ExplainableV4.model_validate(content['explainables'][0])
    ExampleV4.model_validate(content['examples'][0])
    assert theorem.kind == 'theorem'
    assert theorem.id == 'DEMO-INVERSE-THEOREM'
    assert theorem.concept_id == ''
    assert theorem.name == '非零复数的倒数'
    assert theorem.what == r'若 $z=x+iy$ 是非零复数（$x,y$ 为实数），则它有唯一乘法逆元 $z^{-1}=\frac{x-iy}{x^2+y^2}$。'
    assert content['body_markdown'].endswith('\n\n[[EXPLAIN:DEMO-INVERSE-THEOREM|非零复数的倒数]]')
    assert content['concepts'] == [{'role': 'introduced', 'name': theorem.name,
                                    'summary': '每个非零复数都有唯一的乘法逆元。'}]
    assert '[[CONCEPT:C-DEMO-COMPLEX-INVERSE|非零复数的倒数]]' in example['later_unit_example']
    assert '[[EXPLAIN:DEMO-INVERSE-THEOREM|非零复数的倒数]]' in content['examples'][0]['steps'][0]['basis']
    proof = '\n'.join(step.markdown + step.basis for step in theorem.steps)
    for mathematical_fact in (r'x^2+y^2>0', r'(x+iy)(x-iy)=x^2-ixy+ixy-i^2y^2=x^2+y^2', r'u=u(zv)=(uz)v=v'):
        assert mathematical_fact in proof
    assert theorem.what not in content['body_markdown']
    assert all(step.markdown not in content['body_markdown'] for step in theorem.steps)
    assert len(content['explainables']) == 1


@pytest.mark.parametrize('status', ['pass', 'warn', 'fail'])
def test_theorem_review_uses_existing_criteria_call_and_verdict_authority(status):
    content, source = teaching_case()
    content['body_markdown'] = '[[EXPLAIN:THM|测试定理]]'
    content['explainables'] = [{'id': 'THM', 'kind': 'theorem',
        'name': '测试定理', 'what': '当前条件与结论。', 'why': '当前用途。',
        'markdown': '当前证明，故意不提供模型语义真值。'}]
    reason = '离线固定判词：这里只验证既有路由，不代表真实定理审阅。'
    content['concepts'] = [{'role': 'introduced', 'name': '测试定理', 'summary': '当前条件与结论。'}]
    answer = {'blocking_issues': [{'message': reason}] if status == 'fail' else [],
              'warnings': [{'message': reason}] if status == 'warn' else []}
    client = Client([answer])
    with review_override(True):
        report = review_content(content, {}, source, (), None, client).as_dict()
    assert len(client.calls) == 1
    frozen = json.loads(client.calls[0][0][1]['content'])['frozen_context']
    assert frozen['candidate_content']['explainables'] == content['explainables']
    assert frozen['candidate_content']['concepts'] == content['concepts']
    criteria = {row['criterion_id']: row['expected'] for row in frozen['criteria']}
    assert set(criteria) == {'CONTENT-KNOWLEDGE', 'CONTENT-STEPS', 'CONTENT-SELF-CHECKS'}
    assert '本节登记的 summary' in criteria['CONTENT-KNOWLEDGE']
    assert '完整内嵌' in criteria['CONTENT-STEPS'] and '所有证明默认折叠' in criteria['CONTENT-STEPS']
    assert report['status'] == status
