"""Production graph with an offline model, including chapter gates and resume."""
import json
from dataclasses import replace

import pytest

from aiforstudy.contracts.enums import SelectorKind
from aiforstudy.contracts.request import Selectors
from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.pipeline.engine import run_request, resume_request
from aiforstudy.pipeline.services import Providers
from aiforstudy.providers.capabilities import Capability
from support.runner_v5 import TeachingTransport, _request, setup_book, UNIT


class ChapterTransport(TeachingTransport):
    def __init__(self, verdict):
        super().__init__()
        self.verdict = verdict
        self.summaries = []

    def _answer(self, system, user):
        data, _ = json.JSONDecoder().raw_decode(user)
        task = data.get('role_task')
        if task == 'chapter_summary':
            self.summaries.append(data)
            if 'previous_summary' in data:
                return json.dumps({**data['previous_summary'], 'title': '非负整数的取值'})
            return json.dumps({'chapter_id': 'CH01', 'title': '非负整数', 'symbol_table': [
                {'symbol': '$n$', 'meaning': '非负整数', 'scope': '本章'}],
                'items': [{'topic': '边界零的判定', 'when_to_use': '判断零能否取到', 'core_intuition': '非负可以为零',
                           'first_step': '先看取值条件', 'pitfalls': '别漏掉零'}]})
        if task == 'chapter_summary_review':
            self.summaries.append(data)
            issues = [{'message': '符号不一致'}] if self.verdict == 'fail' else []
            return json.dumps({'blocking_issues': issues, 'warnings': []})
        return super()._answer(system, user)


@pytest.mark.parametrize('verdict, quality', [
    ('pass', 'accepted'), ('fail', 'rejected'), ('skipped', 'not_checked')])
def test_recap_review_gate_preview_and_resume(tmp_path, monkeypatch, verdict, quality):
    ws = setup_book(tmp_path)
    write_json_atomic(ws.root / 'config/review_mode.json', {'review': verdict != 'skipped'})
    monkeypatch.setattr('aiforstudy.pipeline.engine.probe_chromium_sandbox',
                        lambda ws: Capability('sandbox:chromium', 'sandbox', True, 'test fixture'))
    request = replace(_request(), selectors=Selectors(kind=SelectorKind.CHAPTERS, values=('CH01',)))
    model = ChapterTransport(verdict)
    result, store, engine = run_request(request, ws, providers=Providers(llm=model))
    assert result.preview_available and not result.failed_nodes and not result.blocked_nodes, store.node_states()
    assert engine.graph.by_id()['chapter_summary:CH01'].requires == ('lesson:CH01', 'lesson:' + UNIT)
    assert store.node_states()['chapter_summary:CH01'].quality_state.value == quality
    assert len(model.summaries) == (1 if verdict == 'skipped' else 2)
    for data in model.summaries:
        assert [row['unit_id'] for row in data['lessons']] == ['CH01', UNIT]
        assert data['input_hash'].startswith('sha256:')
    product = store.work / 'products/chapter_summary/CH01.json'
    assert read_json(product)['payload']['review_outcome']['status'] == verdict
    data_js = store.work / 'legacy/render/CH01/data/data.js'
    data = json.loads(data_js.read_text().split('=', 1)[1].strip().rstrip(';'))
    assert set(data['units']) == {'CH01', UNIT}
    if verdict == 'fail':
        assert not data.get('chapter_summaries') and result.partial
        assert not result.scope_accepted and result.review_status == 'needs_review'
        model.verdict = 'pass'
        result, _, _ = resume_request(request, store.run_id, ws, providers=Providers(llm=model))
        assert len(model.summaries) == 4
        assert model.summaries[2]['feedback']['issues'] == [{'message': '符号不一致'}]
        assert model.summaries[3]['candidate_summary']['title'] == '非负整数的取值'
        assert store.node_states()['chapter_summary:CH01'].quality_state.value == 'accepted'
        assert read_json(product)['payload']['review_outcome']['rounds'] == 1
        assert '非负整数的取值' in data_js.read_text()
        assert all(node.attempt == 1 for node in store.node_states().values()
                   if node.stage not in ('chapter_summary', 'build'))
    else:
        assert data['chapter_summaries']['CH01']['items'][0]['first_step'] == '先看取值条件'
    if verdict == 'pass':
        calls = len(model.calls)
        def resume():
            return resume_request(request, store.run_id, ws, providers=Providers(llm=model))[0]
        resume()
        node = store.node_states()['chapter_summary:CH01']
        assert node.execution_state.value == 'cached' and node.attempt == 1
        original = product.read_bytes()
        product.write_text('{}')
        resume()
        assert product.read_bytes() == original
        assert store.node_states()['chapter_summary:CH01'].attempt == 2
        assert len(model.calls) == calls  # Rebuild from verified journals, no new transport attempts.


def test_chapter_node_fingerprint_tracks_every_lesson_policy_and_prompt(tmp_path, monkeypatch):
    from aiforstudy.pipeline.engine import build_engine
    from aiforstudy.pipeline.runner import Runner
    from aiforstudy.pipeline.state import RunStore, NodeState

    ws = setup_book(tmp_path)
    request = replace(_request(), selectors=Selectors(kind=SelectorKind.ALL))
    engine = build_engine(request, ws, providers=Providers(llm=ChapterTransport('pass')))
    store = RunStore.create(tmp_path / 'runs', request, engine.plan, control=engine.services.control)
    runner = Runner(engine.services, engine.graph, store)
    store.work.mkdir(exist_ok=True)
    runner._request_obj, runner._plan_obj = request, engine.plan
    node = engine.graph.by_id()['chapter_summary:CH01']
    files = []
    for dep in node.requires:
        lesson = engine.graph.by_id()[dep]
        path = store.work / f'{lesson.scope_key}.json'
        path.write_text(dep)
        files.append(path)
        runner._states[dep] = NodeState(dep, 'lesson', lesson.scope_key, outputs=[{'path': str(path)}])
    package = runner._runtime_package_root()
    original = runner._tree_digest
    for relative in ['blocks/content/prompts/chapter_summary.md', 'blocks/content/content_policy.py']:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((package / relative).read_bytes())
        files.append(path)
    def local_digest(path):
        if path.is_relative_to(package):
            copy = tmp_path / path.relative_to(package)
            if copy.is_file():
                return original(copy)
        return original(path)
    monkeypatch.setattr(runner, '_tree_digest', local_digest)
    initial = runner.inputs_digest(node)
    for path in files:
        old = path.read_bytes()
        path.write_bytes(old + b' ')
        assert runner.inputs_digest(node) != initial
        path.write_bytes(old)
        assert runner.inputs_digest(node) == initial


def test_repeated_resume_cannot_replenish_summary_budget(tmp_path, monkeypatch):
    ws = setup_book(tmp_path)
    policy = ws.root / 'config/execution.json'
    write_json_atomic(policy, {**read_json(policy), 'content_repair_rounds_per_object': 1})
    monkeypatch.setattr('aiforstudy.pipeline.engine.probe_chromium_sandbox',
                        lambda ws: Capability('sandbox:chromium', 'sandbox', True, 'test fixture'))
    request = replace(_request(), selectors=Selectors(kind=SelectorKind.ALL))
    model = ChapterTransport('fail')
    _, store, _ = run_request(request, ws, providers=Providers(llm=model), until='chapter_summary')
    for _ in range(2):
        result, _, _ = resume_request(request, store.run_id, ws, providers=Providers(llm=model),
                                      until='chapter_summary')
        assert result.review_status == 'needs_review'
        assert len(model.summaries) == 4
        assert store.node_states()['chapter_summary:CH01'].quality_state.value == 'rejected'
        assert read_json(store.work / 'products/chapter_summary/CH01.json')['payload']['review_outcome']['rounds'] == 1
