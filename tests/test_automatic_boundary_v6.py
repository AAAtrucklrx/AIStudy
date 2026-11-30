from aiforstudy.contracts.enums import ExecutionState
from aiforstudy.pipeline.graph import Node
from aiforstudy.pipeline.runner import _satisfies
from aiforstudy.pipeline.state import NodeState


def test_only_reader_aggregation_accepts_terminal_local_failures():
    upstream = Node('media:CH01-S01', 'media', 'CH01-S01')
    state = NodeState(upstream.node_id, upstream.stage, upstream.scope_key,
                      execution_state=ExecutionState.FAILED)
    assert _satisfies(upstream, state, consumer=Node('build','build','scope'))
    assert not _satisfies(upstream, state, consumer=Node('interaction:CH01-S01','interaction','CH01-S01'))
    state.execution_state = ExecutionState.CANCELLED
    assert not _satisfies(upstream, state, consumer=Node('build','build','scope'))


def test_actual_runner_resume_cannot_recreate_missing_attempt_journal(tmp_path):
    import pytest
    from support.runner_v5 import run_book, TeachingTransport
    from aiforstudy.pipeline.engine import resume_request
    from aiforstudy.pipeline.services import Providers
    result, store, engine, _ = run_book(tmp_path, until='lesson')
    journal = store.root/'execution.json'
    assert journal.is_file()
    journal.unlink()
    client = TeachingTransport()
    with pytest.raises(Exception, match='execution|尝试|记录'):
        resume_request(engine.request, store.run_id, engine.workspace,
                       providers=Providers(llm=client), until='lesson')
    assert client.author_calls == client.review_calls == 0
    assert not journal.exists()
