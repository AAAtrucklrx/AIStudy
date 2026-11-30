from aiforstudy.contracts.enums import ExecutionState
from aiforstudy.pipeline.graph import Node, dispatch_quality_gate
from aiforstudy.pipeline.runner import _satisfies
from aiforstudy.pipeline.state import NodeState


def test_only_reader_aggregation_accepts_terminal_local_failures():
    upstream = Node('audit:CH01-S01', 'audit', 'CH01-S01')
    state = NodeState(upstream.node_id, upstream.stage, upstream.scope_key,
                      execution_state=ExecutionState.FAILED)
    assert _satisfies(upstream, state, consumer=Node('render:CH01','render','CH01'))
    assert not _satisfies(upstream, state, consumer=Node('interaction:CH01-S01','interaction','CH01-S01'))
    state.execution_state = ExecutionState.CANCELLED
    assert not _satisfies(upstream, state, consumer=Node('render:CH01','render','CH01'))


def test_unknown_review_is_not_an_accepted_only_dispatch_gate():
    assert dispatch_quality_gate('media_plan', 'text_audit') is None
    assert dispatch_quality_gate('render', 'audit') is None


def test_actual_runner_resume_cannot_recreate_missing_attempt_journal(tmp_path):
    import pytest
    from support.runner_v5 import run_book, TeachingTransport
    from aiforstudy.pipeline.engine import resume_request
    from aiforstudy.pipeline.services import Providers
    result, store, engine, _ = run_book(tmp_path, until='text_audit')
    journal = store.root/'execution.json'
    assert journal.is_file()
    journal.unlink()
    client = TeachingTransport()
    with pytest.raises(Exception, match='execution|尝试|记录'):
        resume_request(engine.request, store.run_id, engine.workspace,
                       providers=Providers(llm=client), until='text_audit')
    assert client.author_calls == client.review_calls == 0
    assert not journal.exists()
