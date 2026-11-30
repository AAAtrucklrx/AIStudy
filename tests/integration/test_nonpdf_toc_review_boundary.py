"""Real imported-TOC stage preserves drafts and model-boundary control errors."""
from pathlib import Path

import pytest

from aiforstudy.core.digest import digest_file
from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.errors import BudgetExceeded, Cancelled
from aiforstudy.pipeline import preparation, preparation_checks
from aiforstudy.pipeline.engine import build_engine, run_request
from aiforstudy.pipeline.graph import Node
from aiforstudy.pipeline.services import StageContext
from aiforstudy.pipeline.state import RunStore
from support.preparation_book import _mini_book, _request, _tree


class ReviewClient:
    """Only external model I/O is replaced; real review_toc still validates it."""
    def __init__(self, error=None):
        self.error = error

    def chat_json(self, messages, *, tag, images=None):
        if self.error is not None:
            raise self.error
        return {'data': {'decisions': []}, 'cached': False,
                'usage': {'prompt_tokens': 8, 'completion_tokens': 2, 'total_tokens': 10}}


def imported_book(tmp_path, monkeypatch, *, error=None):
    workspace = _mini_book(tmp_path)
    (workspace.root / 'book/parse/toc.review.json').unlink()
    client = ReviewClient(error)
    monkeypatch.setattr(preparation_checks, '_gateway_client',
                        lambda *args, **kwargs: (client, 'offline-test-model'))
    return workspace


def test_nonpdf_toc_review_persists_suggestion_without_applying_it(tmp_path, monkeypatch):
    workspace = imported_book(tmp_path, monkeypatch)
    original = _tree(workspace.root / 'book/parse')
    result, store, _ = run_request(_request('mini-book'), workspace, until='toc')
    node = store.node_states()['toc']
    assert node.execution_state.value == 'succeeded', node.error
    assert node.quality_state.value == 'needs_review'
    payload = read_json(store.work / 'products/toc/toc.json')['payload']
    receipt = payload['review_generated']
    assert receipt['state'] == 'suggested'
    draft = Path(receipt['path'])
    assert draft == store.work / 'toc.review.suggested.json'
    assert receipt['sha256'] == digest_file(draft)
    saved = read_json(draft)
    assert saved['_meta']['file_type'] == 'toc_review'
    assert saved['_meta']['model_calls'] == 1
    assert saved['_meta']['tokens']['total'] == 10
    assert len(saved['suspects']) == 2
    assert saved['decisions'] == []
    assert payload['review']['applied'] == []
    assert payload['blocked_for_release'] is True
    assert result.release_ready is False
    assert _tree(workspace.root / 'book/parse') == original


def test_nonpdf_toc_review_records_model_failure_without_destroying_toc(tmp_path, monkeypatch):
    workspace = imported_book(tmp_path, monkeypatch, error=ValueError('offline model failed'))
    original = _tree(workspace.root / 'book/parse')
    result, store, _ = run_request(_request('mini-book'), workspace, until='toc')
    node = store.node_states()['toc']
    assert node.execution_state.value == 'succeeded', node.error
    assert node.quality_state.value == 'needs_review'
    payload = read_json(store.work / 'products/toc/toc.json')['payload']
    assert payload['toc_nodes_count'] == 2
    assert payload['review_generated']['state'] == 'blocked'
    assert payload['review_generated']['why'] == 'ValueError: offline model failed'
    assert payload['blocked_for_release'] is True
    assert result.release_ready is False
    assert not (store.work / 'toc.review.suggested.json').exists()
    assert _tree(workspace.root / 'book/parse') == original


@pytest.mark.parametrize('error_type', [Cancelled, BudgetExceeded])
def test_nonpdf_toc_review_preserves_control_exception_at_stage_boundary(tmp_path, monkeypatch, error_type):
    stopped = error_type('offline controlled stop')
    workspace = imported_book(tmp_path, monkeypatch, error=stopped)
    request = _request('mini-book')
    engine = build_engine(request, workspace, until='toc')
    services = engine.services
    services.store = RunStore.create(workspace.root / 'runs', request, engine.plan,
                                     control=services.control)
    ctx = StageContext(node=Node('toc', 'toc', 'book'), request=request, plan=engine.plan,
                       workspace=workspace, context=services.context, services=services)
    with pytest.raises(error_type) as caught:
        preparation.toc_stage(ctx)
    assert caught.value is stopped
    assert not (services.store.work / 'toc.review.suggested.json').exists()
    assert not (services.store.work / 'products/toc/toc.json').exists()


@pytest.mark.parametrize('mode', ['full', 'balanced', 'json_only'])
@pytest.mark.parametrize(('error_type', 'status'), [(Cancelled, 'cancelled'),
                                                   (BudgetExceeded, 'budget_stopped')])
def test_nonpdf_toc_review_control_stop_reaches_persisted_run(tmp_path, monkeypatch, error_type, status, mode):
    workspace = imported_book(tmp_path, monkeypatch, error=error_type('offline controlled stop'))
    write_json_atomic(workspace.config / 'review_mode.json', {'mode': mode})
    result, store, _ = run_request(_request('mini-book'), workspace, until='toc')
    assert result.status == status, result.as_dict()
    state = read_json(store.state_path)
    assert state['status'] == status
    final = read_json(store.root / 'final.json')
    assert final['status'] == status
    assert final['scope_accepted'] is False
    assert result.release_ready is False
    assert not (store.work / 'toc.review.suggested.json').exists()
    assert not (store.work / 'products/toc/toc.json').exists()


@pytest.mark.parametrize('mode', ['full', 'balanced', 'json_only'])
def test_budget_stop_blocks_pending_model_nodes_and_preserves_completed_reader(tmp_path, monkeypatch, mode):
    from aiforstudy.contracts.enums import ExecutionState, QualityState
    from aiforstudy.core.review_mode import review_mode
    from aiforstudy.errors import EXIT_BUDGET
    from aiforstudy.pipeline.graph import ExecutionGraph
    from aiforstudy.pipeline.runner import Runner
    from aiforstudy.pipeline.state import NodeState

    workspace = imported_book(tmp_path, monkeypatch)
    write_json_atomic(workspace.config / 'review_mode.json', {'mode': mode})
    request = _request('mini-book')
    engine = build_engine(request, workspace, until='toc', parallelism=1)
    store = RunStore.create(workspace.root / 'runs', request, engine.plan, control=engine.services.control)
    store.save_state({**store.load_state(), 'review_mode': mode})
    # A reader already completed before an independent remaining review stopped.
    # Feed the real body-acceptance logic persistent lesson/render state; do not
    # replace _body_acceptance or its result with a test stub.
    completed = (Node('lesson:CH01', 'lesson', 'CH01'), Node('render:CH01', 'render', 'CH01'))
    for node in completed:
        store.update_node(NodeState(node.node_id, node.stage, node.scope_key,
                                    execution_state=ExecutionState.SUCCEEDED,
                                    quality_state=QualityState.ACCEPTED))
    reader = store.work / 'products/render/CH01.json'
    write_json_atomic(reader, {'payload': {'browser_report': {'status': 'passed'}}})
    reader_bytes = reader.read_bytes()
    graph = ExecutionGraph(nodes=(*completed, Node('toc-a', 'toc', 'book'),
                                 Node('toc-b', 'toc', 'book'),
                                 Node('toc-c', 'toc', 'book', requires=('toc-a',))),
                           goal='deliver', profile='release')
    calls = []

    class StoppedModel(ReviewClient):
        def chat_json(self, *args, **kwargs):
            calls.append(kwargs['tag'])
            raise BudgetExceeded('offline budget exhausted')

    monkeypatch.setattr(preparation_checks, '_gateway_client',
                        lambda *args, **kwargs: (StoppedModel(), 'offline-test-model'))
    runner = Runner(engine.services, graph, store, resume=True,
                    initial_completed={node.node_id for node in completed})
    runner._states = store.node_states()
    with review_mode(mode):
        assert runner._body_acceptance(graph.by_id(), [], {}, []) == (True, [])
    result = runner.run()
    assert result.status == 'budget_stopped', result.as_dict()
    assert result.exit_code == EXIT_BUDGET
    assert not result.scope_accepted and not result.release_ready
    assert calls == ['toc-review-1'], 'independent pending model must not start after budget stop'
    started = [event.node_id for event in store.events_after() if event.kind == 'stage.started']
    assert started == ['toc-a']
    assert any(event.kind == 'budget.stop' for event in store.events_after())
    assert store.load_state()['stop_reason'] == 'offline budget exhausted'
    assert reader.read_bytes() == reader_bytes
    for node in completed:
        assert store.node_states()[node.node_id].execution_state == ExecutionState.SUCCEEDED


def test_budget_stopped_resume_reuses_original_attempt_ledger(tmp_path, monkeypatch):
    from aiforstudy.pipeline.engine import resume_request
    from aiforstudy.pipeline.execution_control import ExecutionScope

    workspace = imported_book(tmp_path, monkeypatch)
    execution = workspace.config_json('execution.json')
    execution['attempt_limits']['transport'] = 1
    write_json_atomic(workspace.config / 'execution.json', execution)
    paid_boundary = []

    def gateway(ctx, **kwargs):
        class ExhaustedModel(ReviewClient):
            def chat_json(self, *args, **kwargs):
                control = ctx.services.control
                attempt = control.acquire_call(
                    ExecutionScope(control.run_id, 'book', 'toc'), fingerprint='offline-fixed-request')
                paid_boundary.append(attempt.transport_attempt)
                attempt.finish('blocked', error='offline budget exhausted')
                raise BudgetExceeded('offline budget exhausted')
        return ExhaustedModel(), 'offline-test-model'

    monkeypatch.setattr(preparation_checks, '_gateway_client', gateway)
    request = _request('mini-book')
    result, store, _ = run_request(request, workspace, until='toc')
    assert result.status == 'budget_stopped'
    before = read_json(store.root / 'execution.json')
    assert paid_boundary == [1]
    assert len(before['attempts']) == 1
    completed = read_json(store.work / 'products/mineru/mineru.json')
    again, restored, _ = resume_request(request, store.run_id, workspace, until='toc')
    after = read_json(restored.root / 'execution.json')
    assert paid_boundary == [1], 'resume must not grant a new transport attempt'
    assert after['attempts'] == before['attempts']
    assert after['policy_digest'] == before['policy_digest']
    assert read_json(restored.work / 'products/mineru/mineru.json') == completed
    assert not again.scope_accepted and not again.release_ready


@pytest.mark.parametrize(('error_type', 'status'), [(BudgetExceeded, 'budget_stopped'),
                                                   (Cancelled, 'cancelled')])
def test_shared_concept_repair_control_stop_finishes_run_and_keeps_consumed_round(
        tmp_path, monkeypatch, error_type, status):
    from aiforstudy.blocks.content.concept_corrections import proposed_corrections, publish_corrections
    from aiforstudy.contracts.enums import ExecutionState, QualityState
    from aiforstudy.core.review_mode import review_mode
    from aiforstudy.pipeline import content_stages, stage_io
    from aiforstudy.pipeline.concept_repairs import collect_body_repairs
    from aiforstudy.pipeline.graph import ExecutionGraph
    from aiforstudy.pipeline.runner import Runner
    from aiforstudy.pipeline.state import NodeState

    workspace = _mini_book(tmp_path)
    write_json_atomic(workspace.config / 'review_mode.json', {'mode': 'balanced'})
    unit, concept = 'CH01-S01', 'C-0001'
    before, after = r'$zz=|z|^2$', r'$z\bar z=|z|^2$'
    write_json_atomic(workspace.root / 'book/parse/concepts.json', {'concepts': [
        {'id': concept, 'name': '模平方', 'type': 'definition', 'formal': before,
         'ownership_unit': unit, 'occurrences': [{'unit_id': unit}]}]})
    request = _request('mini-book')
    engine = build_engine(request, workspace, until='toc', parallelism=1)
    store = RunStore.create(workspace.root / 'runs', request, engine.plan,
                            control=engine.services.control)
    engine.services.store = store
    lesson = Node('lesson:' + unit, 'lesson', unit)
    ctx = StageContext(node=lesson, request=request, plan=engine.plan,
                       workspace=workspace, context=engine.services.context, services=engine.services)
    calls = []

    class Model(ReviewClient):
        def chat_json(self, messages, **kwargs):
            calls.append(kwargs['tag'])
            if self.error is not None:
                raise self.error
            return {'data': {'body_markdown': f'依据 [[CONCEPT:{concept}|模平方]] 得 {before}'}}

    model = Model()
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (model, 'offline-model'))
    with review_mode('balanced'):
        produced = content_stages.lesson_stage(ctx)
        assert produced.execution_state == ExecutionState.SUCCEEDED, produced.as_dict()
        source = content_stages._frozen_context(ctx)
        correction = {'id': 'fix-' + concept, 'original': before, 'corrected': after,
                      'reason': '模平方应与共轭相乘。',
                      'source_refs': [{'kind': 'concept', 'concept_id': concept,
                                       'json_pointer': '/formal'}]}
        corrected_content = {'unit_id': unit, 'corrections': [correction]}
        proposals, _ = proposed_corrections(corrected_content, source)
        publish_corrections(store.work / 'products', proposals, content=corrected_content,
                            reviewed_context=source,
                            report={'decision': 'accepted', 'verdicts': [{'status': 'pass', 'reason': '已复核'}]})
        discovered = collect_body_repairs(store.work / 'products')
    assert set(discovered) == {unit}
    original = _tree(store.work / 'products/content' / unit / 'revisions')
    store.update_node(NodeState(lesson.node_id, lesson.stage, unit,
                                execution_state=ExecutionState.SUCCEEDED,
                                quality_state=QualityState.NOT_CHECKED,
                                outputs=[ref.as_dict() for ref in produced.outputs]))
    store.save_state({**store.load_state(), 'review_mode': 'balanced'})
    graph = ExecutionGraph(nodes=(lesson, Node('text_audit:' + unit, 'text_audit', unit,
                                               requires=(lesson.node_id,)),
                                  Node('toc-pending', 'toc', 'book')),
                           goal='deliver', profile='release')
    model.error = error_type('shared concept repair stopped')
    calls.clear()
    runner = Runner(engine.services, graph, store, resume=True, initial_completed={lesson.node_id})
    result = runner.run()
    assert result.status == status, result.as_dict()
    assert not result.scope_accepted and not result.release_ready
    state = store.load_state()
    assert state['status'] == status
    repair = state['repair_states'][unit]
    assert repair['content_rounds_used'] == 1
    assert repair['content_rounds_by_artifact'] == {'lesson:' + unit: 1}
    assert repair['active_batch_id']
    assert repair['active_batch_context']['origin_node_id'] == 'text_audit:' + unit
    assert len(calls) == 1 and calls[0].startswith('content-repair:')
    assert _tree(store.work / 'products/content' / unit / 'revisions') == original
    assert read_json(discovered[unit]['path'])['dispatched'] is False
    assert not any(event.kind == 'stage.started' for event in store.events_after())
    assert any(event.kind == 'run.finished' for event in store.events_after())
    assert any(event.kind == 'budget.stop' for event in store.events_after()) == (error_type is BudgetExceeded)
    # Restart the real Runner from this reservation: the first consumed round
    # stays charged and only the second, already configured round remains.
    restored = build_engine(request, workspace, until='toc', parallelism=1)
    resumed = Runner(restored.services, graph, store, resume=True,
                     initial_completed={lesson.node_id})
    again = resumed.run()
    assert again.status == status
    restored_repair = store.load_state()['repair_states'][unit]
    assert restored_repair['content_rounds_used'] == 2
    assert restored_repair['content_rounds_by_artifact'] == {'lesson:' + unit: 2}
    assert restored_repair['active_batch_id'] != repair['active_batch_id']
    assert any(row['batch_id'] == repair['active_batch_id'] and row['state'] == 'interrupted_closed'
               for row in restored_repair['history'])
    assert len(calls) == 2 and all(tag.startswith('content-repair:') for tag in calls)
    assert _tree(store.work / 'products/content' / unit / 'revisions') == original


def test_budget_reason_takes_precedence_over_simultaneous_network_pause(tmp_path, monkeypatch):
    workspace = imported_book(tmp_path, monkeypatch)

    def gateway(ctx, **kwargs):
        class StoppedModel(ReviewClient):
            def chat_json(self, *args, **kwargs):
                # A second channel may have paused the shared network gate
                # while this already in-flight call reports a budget stop.
                ctx.services.control.network_gate.paused = True
                raise BudgetExceeded('offline budget outranks network pause')
        return StoppedModel(), 'offline-model'

    monkeypatch.setattr(preparation_checks, '_gateway_client', gateway)
    result, store, _ = run_request(_request('mini-book'), workspace, until='toc')
    assert result.status == 'budget_stopped'
    assert store.load_state()['stop_reason'] == 'offline budget outranks network pause'
    assert 'offline budget outranks network pause' in result.recovery_hint


def test_budget_stop_drains_inflight_model_before_finishing(tmp_path, monkeypatch):
    from threading import Event
    from aiforstudy.pipeline.graph import ExecutionGraph
    from aiforstudy.pipeline.runner import Runner

    workspace = imported_book(tmp_path, monkeypatch)
    request = _request('mini-book')
    engine = build_engine(request, workspace, until='toc', parallelism=2)
    store = RunStore.create(workspace.root / 'runs', request, engine.plan,
                            control=engine.services.control)
    second_started, second_stopped = Event(), Event()
    calls = []

    def gateway(ctx, **kwargs):
        class ConcurrentModel(ReviewClient):
            def chat_json(self, *args, **kwargs):
                calls.append(ctx.node.node_id)
                if ctx.node.node_id == 'toc-a':
                    assert second_started.wait(5), 'second real stage never reached its model boundary'
                    raise BudgetExceeded('parallel budget stop')
                assert ctx.node.node_id == 'toc-b', 'pending model dispatched after stop'
                second_started.set()
                # The model boundary cooperates with the existing stop token;
                # the real scheduler must wait for this in-flight stage.
                assert ctx.services.cancel._event.wait(5), 'budget did not signal active worker'
                try:
                    ctx.services.cancel.checkpoint()
                finally:
                    second_stopped.set()
        return ConcurrentModel(), 'offline-model'

    monkeypatch.setattr(preparation_checks, '_gateway_client', gateway)
    graph = ExecutionGraph(nodes=tuple(Node('toc-' + name, 'toc', 'book') for name in 'abc'),
                           goal='deliver', profile='release')
    result = Runner(engine.services, graph, store).run()
    assert result.status == 'budget_stopped'
    assert sorted(calls) == ['toc-a', 'toc-b']
    assert second_stopped.is_set()
    assert store.node_states()['toc-b'].execution_state.value == 'cancelled'
    assert store.node_states()['toc-c'].execution_state.value == 'cancelled'
    events = store.events_after()
    assert sum(event.kind == 'budget.stop' for event in events) == 1
    assert events[-1].kind == 'run.finished'
