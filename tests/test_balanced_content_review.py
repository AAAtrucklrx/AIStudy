"""Balanced review inspects a complete unit without reinstating representation gates."""
from copy import deepcopy
import json

import pytest

from aiforstudy.core.review_mode import review_override
from aiforstudy.blocks.content.review import review_content
from support.content_case import teaching_case


IDS = ('CONTENT-KNOWLEDGE', 'CONTENT-STEPS', 'CONTENT-SELF-CHECKS')


def verdicts(status='pass'):
    return {'verdicts': [{'criterion_id': key, 'version': 1, 'status': status,
                         'reason': '正文定义与条件正确；本节无额外推导或自测要求。',
                         'evidence_refs': []} for key in IDS]}


class Client:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = []

    def chat_json(self, messages, **kwargs):
        self.calls.append((deepcopy(messages), kwargs))
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else {'data': deepcopy(answer)}


def review(client, **kwargs):
    content, source = teaching_case()
    content.update(teaching_plan={'claims': [{'id': 'broken', 'source_refs': []}]},
                   math_models=[{'unmodeled': True}])
    with review_override(True):
        return review_content(content, {}, source, (), None, client, **kwargs).as_dict()


def test_one_complete_unit_request_allows_extra_response_fields():
    answer = {'blocking_issues': [], 'warnings': [], 'optional': 'ignored'}
    client = Client([answer])
    assert review(client) == {'status': 'pass', 'issues': [], 'warnings': [], 'rounds': 0}
    assert len(client.calls) == 1
    request = json.loads(client.calls[0][0][1]['content'])['frozen_context']
    assert len(request['criteria']) == 3
    assert request['candidate_content']['body_markdown'] == teaching_case()[0]['body_markdown']


def test_format_correction_is_durable_and_does_not_touch_body(tmp_path):
    client = Client([{'blocking_issues': False, 'warnings': []}, {'blocking_issues': [], 'warnings': []}])
    journal = tmp_path / 'review.json'
    assert review(client, correction_journal=journal)['status'] == 'pass'
    assert review(client, correction_journal=journal)['status'] == 'pass'
    assert len(client.calls) == 2
    correction = json.loads(client.calls[1][0][-1]['content'])
    assert correction['errors'][0]['path'] == '/blocking_issues'


def test_transport_failure_remains_actual_error():
    with pytest.raises(RuntimeError, match='provider outage 503'):
        review(Client([RuntimeError('provider outage 503')]))


@pytest.mark.parametrize(('answer', 'status'), [
    ({'blocking_issues': [], 'warnings': []}, 'pass'),
    ({'blocking_issues': [], 'warnings': [{'message': '可以换一个类比。'}]}, 'warn'),
    ({'blocking_issues': [{'message': '公式漏了负号。'}], 'warnings': []}, 'fail'),
])
def test_content_review_severity_comes_from_issue_lists(answer, status):
    report = review(Client([answer]))
    assert report['status'] == status
    assert report['issues'] == answer['blocking_issues']
    assert report['warnings'] == answer['warnings']


def test_format_correction_cannot_discard_an_already_read_blocking_issue():
    blocking = [{'message': '这一步把必要条件漏掉了。'}]
    client = Client([{'blocking_issues': blocking, 'warnings': False},
                     {'blocking_issues': [], 'warnings': []}])
    report = review(client)
    assert report['status'] == 'fail'
    assert report['issues'] == blocking
    assert len(client.calls) == 2


def _rolling_run(tmp_path, *, first_status, selected, overlap=False, stop_after_first=False):
    from dataclasses import replace
    from threading import Event
    from aiforstudy.contracts.stage import StageResult
    from aiforstudy.core.jsonio import read_json, write_json_atomic
    from aiforstudy.pipeline.content_stages import lesson_stage
    from aiforstudy.pipeline.engine import build_engine
    from aiforstudy.pipeline.graph import ExecutionGraph, PREPARATION_STAGES, build_graph
    from aiforstudy.pipeline.runner import Runner
    from aiforstudy.pipeline.services import Providers, StageRegistry
    from aiforstudy.pipeline.state import RunStore
    from support.runner_v5 import setup_book, TeachingTransport, _request

    first, second, third = 'CH01', 'CH01-S01', 'CH01-S02'
    workspace = setup_book(tmp_path)
    parse = workspace.root / 'book/parse'
    chapters = read_json(parse / 'chapters.json')
    chapters['lesson_units'].append({'unit_id': third, 'chapter': 'CH01', 'level': 'section',
                                     'title': '第三个单元', 'original_text': f'original_text/{third}.md'})
    write_json_atomic(parse / 'chapters.json', chapters)
    (parse / f'original_text/{third}.md').write_text(teaching_case()[1]['source_text'])
    write_json_atomic(workspace.root / 'config/review_mode.json', {'review': first_status != 'skipped'})
    config = workspace.root / 'config/execution.json'
    write_json_atomic(config, {**read_json(config), 'content_repair_rounds_per_object': 0})
    media_started, interaction_started, next_author_started = Event(), Event(), Event()

    class Transport(TeachingTransport):
        def __init__(self):
            super().__init__()
            self.author_concepts = {}

        def _answer(self, system, user):
            from support.prompt_context import expand_prompt_material
            request, _ = json.JSONDecoder().raw_decode(user)
            context = expand_prompt_material(request, request)['frozen_context']
            if request['role_task'] == 'author':
                unit = context['unit_id']
                self.author_concepts[unit] = [row for row in context['reference_catalog']['entries']
                                              if row['kind'] == 'CONCEPT']
                if overlap and unit == second:
                    next_author_started.set()
                    assert media_started.wait(10) and interaction_started.wait(10)
                response = json.loads(super()._answer(system, user))
                if unit == first:
                    response['content']['concepts'] = [
                        {'role': 'introduced', 'name': '非负整数', 'summary': '大于或等于零的整数。'},
                        {'role': 'introduced', 'name': '非负 整数', 'summary': '同名重复。'},
                    ]
                elif unit == third:
                    response['content']['body_markdown'] += '\n\n[[EXPLAIN:LOCAL|非负整数]]'
                    response['content']['explainables'] = [
                        {'id': 'LOCAL', 'kind': 'definition', 'name': '非负整数',
                         'what': '大于或等于零的整数。'},
                    ]
                elif self.author_concepts[unit]:
                    cid = self.author_concepts[unit][0]['id']
                    response['content']['body_markdown'] += f'复用[[CONCEPT:{cid}|非负整数]]。'
                return json.dumps(response, ensure_ascii=False)
            unit = context['candidate_content']['unit_id']
            return json.dumps({
                'blocking_issues': [{'message': '定义错误'}] if unit == first and first_status == 'fail' else [],
                'warnings': [{'message': '可再举一例'}] if unit == first and first_status == 'warn' else [],
            }, ensure_ascii=False)

    def downstream(ctx):
        if overlap and ctx.node.scope_key == first:
            if ctx.node.stage == 'media':
                media_started.set()
                assert next_author_started.wait(10) and interaction_started.wait(10)
            elif ctx.node.stage == 'interaction':
                interaction_started.set()
        return StageResult.ok(ctx.node.stage)

    transport = Transport()
    registry = StageRegistry({'lesson': lesson_stage, 'media': downstream, 'interaction': downstream})
    engine = build_engine(replace(_request(), parallelism=3), workspace,
                          providers=Providers(llm=transport), stage_registry=registry)
    plan = replace(engine.plan, resolved_scope=selected)
    full = build_graph(plan, until='interaction')
    nodes = tuple(replace(node, requires=tuple(dep for dep in node.requires if dep not in PREPARATION_STAGES))
                  for node in full.nodes if node.stage not in PREPARATION_STAGES)
    graph = ExecutionGraph(nodes, goal='deliver', profile='release')
    store = RunStore.create(tmp_path / 'runs', engine.request, plan, control=engine.services.control)
    engine.services.store = store
    if stop_after_first:
        prefix = replace(graph, nodes=tuple(node for node in nodes if node.scope_key == first))
        Runner(engine.services, prefix, store).run()
    runner = Runner(engine.services, graph, store, resume=stop_after_first)
    if not stop_after_first:
        runner.run()
    return transport, runner


@pytest.mark.parametrize('status', ['pass', 'warn', 'fail', 'skipped'])
def test_rolling_author_only_reuses_accepted_prior_concepts(tmp_path, status):
    from aiforstudy.core.jsonio import read_json

    first, second = 'CH01', 'CH01-S01'
    transport, runner = _rolling_run(tmp_path, first_status=status, selected=(first, second))
    assert list(transport.author_concepts) == [first, second]
    assert transport.author_concepts[first] == []
    table = runner.store.work / 'products/concept_registry.json'
    if status in ('fail', 'skipped'):
        assert transport.author_concepts[second] == []
        assert not table.exists()
        expected = 'blocked' if status == 'fail' else 'succeeded'
        assert runner.store.node_states()[f'media:{first}'].execution_state.value == expected
    else:
        [concept] = transport.author_concepts[second]
        assert (concept['label'], concept['unit_id'], concept['markdown']) == (
            '非负整数', first, '大于或等于零的整数。')
        [stored] = read_json(table)['concepts']
        assert stored['id'] == concept['id'] and stored['introduced_in'] == first
        lesson = read_json(runner.store.work / f'products/lesson/{second}.json')['payload']
        assert f"[[CONCEPT:{stored['id']}|非负整数]]" in lesson['content']['body_markdown']


def test_first_media_and_interaction_start_while_next_lesson_is_writing(tmp_path):
    _, runner = _rolling_run(tmp_path, first_status='pass', selected=('CH01', 'CH01-S01'), overlap=True)
    states = runner.store.node_states()
    for node in ('lesson:CH01-S01', 'media:CH01', 'interaction:CH01'):
        assert states[node].execution_state.value == 'succeeded', states[node].error


def test_single_later_section_can_write_with_an_empty_registry(tmp_path):
    from aiforstudy.core.jsonio import read_json

    third = 'CH01-S02'
    transport, runner = _rolling_run(tmp_path, first_status='pass', selected=(third,))
    assert transport.author_concepts == {third: []}
    assert runner.store.node_states()[f'lesson:{third}'].execution_state.value == 'succeeded'
    lesson = read_json(runner.store.work / f'products/lesson/{third}.json')['payload']
    assert '[[EXPLAIN:LOCAL|非负整数]]' in lesson['content']['body_markdown']
    assert not (runner.store.work / 'products/concept_registry.json').exists()



@pytest.mark.parametrize('remove_registry', [False, True])
def test_resume_uses_accepted_concepts_without_reauthoring_first_lesson(tmp_path, remove_registry):
    from aiforstudy.core.jsonio import read_json

    first, second = 'CH01', 'CH01-S01'
    transport, runner = _rolling_run(tmp_path, first_status='pass', selected=(first, second),
                                     stop_after_first=True)
    table = runner.store.work / 'products/concept_registry.json'
    prior = table.read_bytes()
    [concept] = read_json(table)['concepts']
    if remove_registry:
        table.unlink()
    transport.author_concepts.clear()
    runner.run()
    assert list(transport.author_concepts) == [second]
    assert [entry['id'] for entry in transport.author_concepts[second]] == [concept['id']]
    assert table.read_bytes() == prior
    state = runner.store.node_states()[f'lesson:{first}']
    assert state.execution_state.value == 'cached' and state.attempt == 1


def test_prompts_drop_mandatory_math_models_and_clarify_deferred_media_rendering():
    from aiforstudy.blocks.content.content_policy import load_content_policy
    from aiforstudy.blocks.content.prompt import build_content_messages
    from aiforstudy.blocks.content.review import BALANCED_CRITERIA
    from aiforstudy.core.prompt_assets import load_prompt_asset

    policy = load_content_policy()
    author_sys = build_content_messages('author', {}, policy)[0]['content']
    reviewer_sys = build_content_messages('reviewer', {}, policy)[0]['content']
    assets = '\n'.join(
        load_prompt_asset(name).text
        for name in ('content/author.md', 'content/common.md', 'content/repair.md')
    )

    for text in (author_sys, reviewer_sys, assets):
        assert '例题必须真正建模' not in text
        assert '必须把这些对象与条件写进 content.math_models' not in text
        assert 'math_model_ids' not in text

    criteria_text = '\n'.join(expected for _, expected in BALANCED_CRITERIA)
    for text in (reviewer_sys, criteria_text):
        assert 'author_media' in text
        assert 'media 阶段' in text
        assert 'placement' in text
        assert '不要报错或发警告' in text
