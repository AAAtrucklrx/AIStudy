"""User-confirmed outer retry, merged review, and content-only repair behavior."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from support.content_case import teaching_case, authoring
from test_content_generation_v3 import context as stage_context
from test_content_repair_rewrite_rounds import setup, open_repair_batch, REPAIR_TAG
from aiforstudy.blocks.content.source_context import SourceContext
from aiforstudy.pipeline import content_stages as stages, stage_io as T


def batch(number, tickets):
    return SimpleNamespace(batch_id=f'outer-{number}', round=number, jobs=[SimpleNamespace(
        owner='lesson', kind='text_content', ticket_ids=tickets)])


def test_no_draft_outer_round_has_previous_response_and_new_call(tmp_path, monkeypatch):
    client, _ = setup(tmp_path, monkeypatch, {'content-author:U': ['incomplete', 'incomplete', 'incomplete', 'repair']})
    ctx = stage_context(tmp_path)
    rejected = stages.lesson_stage(ctx)
    assert rejected.execution_state.value == 'blocked'
    assert rejected.repair_requests
    ctx.repair_batch = batch(1, list(rejected.repair_requests[0].ticket_ids))
    fixed = stages.lesson_stage(ctx)
    assert fixed.execution_state.value == 'succeeded', fixed.error
    requests = [m for tag,m in zip(client.calls,client.requests) if tag == 'content-author:U']
    assert len(requests) == 2
    assert 'original_response' in json.dumps(requests[1])
    assert 'body_markdown' in json.dumps(requests[1])
    # Same reserved round replays its accepted response without another API call.
    again = stages.lesson_stage(ctx)
    assert again.execution_state.value == 'succeeded', again.error
    assert client.calls.count('content-author:U') == 2


def test_rejected_rewrite_keeps_body_and_passes_feedback_to_next_round(tmp_path, monkeypatch):
    ctx, client, tickets = open_repair_batch(tmp_path, monkeypatch,
        {'content-author:U': ['author'], REPAIR_TAG: ['incomplete', 'incomplete', 'incomplete', 'repair']})
    ids = [t['ticket_id'] for t in tickets]
    ctx.repair_batch = batch(1, ids)
    before = stages.load_content(ctx)[0]
    result = stages.lesson_stage(ctx)
    assert result.execution_state.value == 'blocked'
    feedback = next(row['feedback'] for row in result.findings if row['code']=='CONTENT_REJECTED')
    assert feedback['original_response']['content']['body_markdown'] == ''
    assert feedback['ticket_refs'] == ids
    assert stages.load_content(ctx)[0] == before
    ctx.repair_feedback = feedback
    ctx.repair_batch = batch(2, ids)
    result = stages.lesson_stage(ctx)
    assert result.execution_state.value == 'succeeded', result.error
    request = json.loads(client.requests[-1][1]['content'])['frozen_context']
    assert request['previous_rejection']['original_response']['content']['body_markdown'] == ''
    assert request['content']['body_markdown'] == before['body_markdown']


def test_unknown_gets_content_repair_without_claiming_known_error(tmp_path, monkeypatch):
    client, _ = setup(tmp_path, monkeypatch, {'content-author:U': ['repair']})
    original = client._verdicts
    def unknown(payload):
        rows = original(payload)
        for row in rows:
            row.update(status='unknown', reason='证据不足，请补充当前步骤的条件和依据。')
        return rows
    client._verdicts = unknown
    ctx = stage_context(tmp_path)
    assert stages.lesson_stage(ctx).execution_state.value == 'succeeded'
    ctx.node.stage = 'text_audit'
    result = stages.text_audit_stage(ctx)
    assert result.execution_state.value == 'succeeded', result.error
    payload = json.loads((stages._root(ctx)/'text_audit/U.json').read_text())['payload']
    assert payload['review_outcome']['status'] == 'unverified'
    assert result.repair_requests
    assert all(d.owner == 'lesson' for d in result.repair_requests)


def test_changed_body_with_same_verdict_uses_available_rounds(tmp_path):
    from test_repair_runtime import _make_emitter, _engine_with, _mk, _events, UNIT
    from aiforstudy.pipeline.engine import execute
    emitter = _make_emitter([[_mk()]], always_request=True)
    engine, _ = _engine_with(emitter, tmp_path, until='lesson')
    _, store = execute(engine)
    batches = [e for e in _events(store,'repair.batch.planned') if e.scope_key==UNIT]
    stops = [e for e in _events(store,'repair.stopped') if e.scope_key==UNIT]
    assert len(batches) == 2
    assert stops[-1].data['stopped_by'] == 'content_rounds_exhausted'


def test_body_repair_publishes_without_entering_any_media_validator(tmp_path, monkeypatch):
    ctx, client, tickets = open_repair_batch(tmp_path, monkeypatch,
        {'content-author:U': ['author'], REPAIR_TAG: ['repair']})
    before = stages.load_author_media(ctx, stages.load_content(ctx)[0])
    from aiforstudy.blocks.media import author_requirements as media
    def forbidden(*a, **kw):
        raise AssertionError('Body repair must defer all media validation')
    monkeypatch.setattr(media,'bind_author_requirements',forbidden)
    monkeypatch.setattr(media,'validate_author_artifact',forbidden)
    result = stages.lesson_stage(ctx)
    assert result.execution_state.value == 'succeeded', result.error
    head = json.loads((stages._root(ctx)/'content/U/current.json').read_text())
    carried = json.loads(__import__('pathlib').Path(head['author_media_ref']['path']).read_text())
    assert carried['requirements'] == before['requirements']


def test_unavailable_reviewer_does_not_invent_body_findings(tmp_path, monkeypatch):
    from test_decision_content_review_guard import audit, Reviewer
    result,payload = audit(tmp_path,monkeypatch,reviewer=Reviewer(TimeoutError('temporary timeout')))
    assert payload['review_outcome']['status'] == 'unverified'
    assert not result.repair_requests


@pytest.mark.parametrize('statuses', [('unknown','fail','unknown'), ('fail','unknown','unknown')])
def test_unknown_retains_same_body_confirmed_failure(tmp_path, monkeypatch, statuses):
    from test_decision_content_review_guard import audit, Reviewer
    from aiforstudy.blocks.audit.contracts import validate_ticket
    previous=[]; expected_known=False
    for status in statuses:
        result,payload = audit(tmp_path,monkeypatch,previous=previous,
            reviewer=Reviewer(failed_rule='SOURCE-FIDELITY' if status=='fail' else None))
        expected_known |= status == 'fail'
        assert payload['review_outcome']['status'] == ('known_error' if expected_known else 'unverified')
        previous=[validate_ticket(t) for t in payload['tickets']]


def test_generation_infrastructure_failure_has_outer_feedback(tmp_path):
    from aiforstudy.blocks.content import generation_corrections as G
    class Unavailable:
        def chat_json(self,*a,**kw):
            raise TimeoutError('temporary provider timeout')
    path=tmp_path/'attempt.json'
    with pytest.raises(Exception):
        G.run_local_generation([{'role':'user','content':'generate'}],Unavailable(),lambda x:x,
            tag='content-author:U',correction_tag='unused',correction_journal=path)
    feedback=json.loads(path.read_text())['merged_feedback']
    assert feedback['kind']=='transport'
    assert feedback['errors'][0]['passing_criterion']
