"""Real preparation consumers must recheck changed run-local source products."""
import json

from aiforstudy.pipeline.engine import resume_request
from aiforstudy.pipeline.services import Providers
from support.runner_v5 import UNIT, run_book


def test_changed_prepared_body_cannot_reuse_prior_proof(tmp_path):
    result, store, engine, transport = run_book(tmp_path)
    assert result.status == 'succeeded'
    path = engine.services.context.parse / 'body.json'
    payload = json.loads(path.read_text())
    payload['unconfirmed'].append({'body_node': UNIT, 'reason': 'unresolved offline evidence'})
    path.write_text(json.dumps(payload))
    again, resumed, _ = resume_request(engine.request, store.run_id, engine.services.workspace,
        providers=Providers(llm=transport), until='body')
    assert resumed.node_states()['structure'].execution_state.value != 'cached', again.as_dict()
    assert again.status != 'succeeded', again.as_dict()


def test_preparation_dependencies_do_not_include_files_generated_later(tmp_path):
    result, store, engine, transport = run_book(tmp_path)
    assert result.status == 'succeeded'
    calls = len(transport.calls)
    before = {name:row.attempt for name,row in store.node_states().items()}
    again, resumed, _ = resume_request(engine.request, store.run_id, engine.services.workspace,
        providers=Providers(llm=transport), until='text_audit')
    assert again.status == 'succeeded', again.as_dict()
    assert len(transport.calls) == calls
    assert {name:row.attempt for name,row in resumed.node_states().items()} == before
