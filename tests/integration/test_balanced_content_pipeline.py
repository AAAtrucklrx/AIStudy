"""The real lesson, text audit and media entries with offline provider replies."""
import json

import pytest

from aiforstudy.core.review_mode import review_override
from aiforstudy.pipeline import content_stages, media_stages, stage_io
from test_balanced_content_review import Client
from test_content_generation_v3 import context


def review_reply(*, issue=None, warning=None):
    return {
        'blocking_issues': [{'message': issue}] if issue else [],
        'warnings': [{'message': warning}] if warning else [],
    }


@pytest.mark.parametrize('warning', [None, '可选：补一个相近的例子。'])
def test_pass_and_warn_allow_media_without_content_repair(tmp_path, monkeypatch, warning):
    client = Client([{'body_markdown': '非负整数包括 0。'}, review_reply(warning=warning)])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *a, **k: (client, 'offline'))
    with review_override(True):
        lesson = content_stages.lesson_stage(context(tmp_path))
        assert lesson.execution_state.value == 'succeeded', lesson.error
        audit = content_stages.text_audit_stage(context(tmp_path, 'text_audit'))
        assert audit.quality_state.value == 'accepted'
        plan = media_stages.media_plan_stage(context(tmp_path, 'media_plan'))
        assert plan.execution_state.value == 'succeeded', plan.error
        figures = media_stages.figures_stage(context(tmp_path, 'figures'))
        assert figures.quality_state.value == 'accepted', figures.error
    payload = json.loads(plan.outputs[0].path.read_text())['payload']
    assert payload['requests'] == []
    assert len(client.calls) == 2
    summary = json.loads(figures.outputs[0].path.read_text())['payload']['review_outcome']
    assert summary['status'] == ('warn' if warning else 'pass')
    assert summary['warnings'] == review_reply(warning=warning)['warnings']


@pytest.mark.parametrize('repaired', [True, False])
def test_hard_error_stays_in_lesson_and_preserves_final_draft(tmp_path, monkeypatch, repaired):
    issue = '非负整数包括 0，请改回必要条件。'
    initial = {'body_markdown': '非负整数不包括 0。'}
    next_draft = {'body_markdown': '非负整数包括 0。'} if repaired else {'body_markdown': '非负整数从 1 开始。'}
    client = Client([initial, review_reply(issue=issue), next_draft, review_reply(issue=None if repaired else issue)])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *a, **k: (client, 'offline'))
    with review_override(True):
        ctx = context(tmp_path)
        ctx.services.control.policy.content_repair_rounds_per_object = 1
        result = content_stages.lesson_stage(ctx)
        assert result.execution_state.value == 'succeeded', result.error
        assert content_stages.lesson_stage(ctx).execution_state.value == 'succeeded'
        audit = content_stages.text_audit_stage(context(tmp_path, 'text_audit'))
        assert audit.execution_state.value == ('succeeded' if repaired else 'failed')
        plan = media_stages.media_plan_stage(context(tmp_path, 'media_plan'))
        assert plan.execution_state.value == ('succeeded' if repaired else 'blocked')
    assert len(client.calls) == 4
    repair = json.loads(client.calls[2][0][1]['content'])['frozen_context']
    assert repair['content']['body_markdown'] == initial['body_markdown']
    assert repair['issues'] == review_reply(issue=issue)['blocking_issues']
    assert content_stages.load_content(ctx)[0]['body_markdown'] == next_draft['body_markdown']
    summary = json.loads(audit.outputs[0].path.read_text())['payload']['review_outcome']
    assert summary['rounds'] == 1
    assert summary['status'] == ('pass' if repaired else 'fail')


def test_review_protocol_exhaustion_preserves_the_body_without_semantic_repair(tmp_path, monkeypatch):
    client = Client([{'body_markdown': '完整正文。'}, *([{'blocking_issues': False, 'warnings': []}] * 3)])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *a, **k: (client, 'offline'))
    with review_override(True):
        result = content_stages.lesson_stage(context(tmp_path))
        assert result.execution_state.value == 'succeeded', result.error
        audit = content_stages.text_audit_stage(context(tmp_path, 'text_audit'))
        body = content_stages.load_content(context(tmp_path))[0]
    assert body['body_markdown'] == '完整正文。'
    assert audit.quality_state.value == 'needs_review'
    summary = json.loads(audit.outputs[0].path.read_text())['payload']['review_outcome']
    assert summary['status'] == 'skipped'
    assert summary['rounds'] == 0
    assert len(client.calls) == 4


def test_warn_allows_finishing_a_requested_image(tmp_path, monkeypatch):
    from aiforstudy.blocks.media import validation
    from aiforstudy.core.digest import digest_file
    from test_balanced_media_review import PROGRAM, Reviewer, offline_renderer

    offline_renderer(monkeypatch)
    monkeypatch.setattr(validation, 'capture_display', lambda path, **kwargs: [
        {'image_path': str(path), 'image_hash': digest_file(path)}])
    monkeypatch.setattr(media_stages, '_capabilities', lambda ctx: {'kinds': ['drawing']})
    monkeypatch.setattr(media_stages, 'resource_dependencies', lambda *a: {})
    lesson = {'content': {'body_markdown': '向量终点是 (2, 1)。'}, 'media_requirements': {
        'requests': [{'request_key': 'vector', 'kind': 'image', 'caption': '观察向量终点'}],
        'decisions': [],
    }}
    client = Client([lesson, review_reply(warning='可选：换个类比。'), PROGRAM])
    reviewer = Reviewer([review_reply()])
    monkeypatch.setattr(stage_io, '_gateway_client',
        lambda *a, role, **k: (reviewer if role == 'judge' else client, 'offline'))
    with review_override(True):
        result = content_stages.lesson_stage(context(tmp_path))
        assert result.error is None, result.error
        content_stages.text_audit_stage(context(tmp_path, 'text_audit'))
        plan = media_stages.media_plan_stage(context(tmp_path, 'media_plan'))
        assert plan.error is None, plan.error
        figures = media_stages.figures_stage(context(tmp_path, 'figures'))
        assert figures.quality_state.value == 'accepted', figures.as_dict()
    rows = json.loads(figures.outputs[0].path.read_text())['payload']['requests']
    assert len(rows) == 1 and rows[0]['state'] == 'fulfilled' and rows[0]['resources']
    assert len(rows[0]['code_attempts']) == 1
    assert len(client.calls) == 3 and len(reviewer.calls) == 1


def test_runner_renders_text_preview_after_hard_review_failure(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from aiforstudy.checks import offline
    from support.runner_v5 import TeachingTransport, run_book

    monkeypatch.setattr(offline, 'check_browser_execution', lambda *a, **k: SimpleNamespace(
        as_dict=lambda: {'status': 'accepted', 'ok': True}))
    result, store, _, transport = run_book(tmp_path,
        transport=TeachingTransport(reject_first=True, refuse_repair=True), until='render')
    states = store.node_states().values()
    assert any(node.stage == 'text_audit' and node.execution_state.value == 'failed' for node in states)
    assert all(node.execution_state.value == 'blocked' for node in states if node.stage == 'media_plan')
    assert result.preview_available and not result.scope_accepted, result.as_dict()
    assert transport.content_repairs > 0


def test_disabled_review_only_calls_the_author(tmp_path, monkeypatch):
    client = Client([{'body_markdown': '该正文可供预览。'}])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *a, **k: (client, 'offline'))
    with review_override(False):
        lesson = content_stages.lesson_stage(context(tmp_path))
        assert lesson.error is None, lesson.error
        audit = content_stages.text_audit_stage(context(tmp_path, 'text_audit'))
        assert audit.quality_state.value == 'not_checked'
    payload = json.loads(audit.outputs[0].path.read_text())['payload']
    assert payload['review_outcome'] == {'status': 'skipped', 'issues': [], 'warnings': [], 'rounds': 0}
    assert len(client.calls) == 1


def test_historical_spent_rounds_do_not_reopen_repair_budget(tmp_path, monkeypatch):
    from aiforstudy.core.jsonio import write_json_atomic

    write_json_atomic(tmp_path / 'state.json', {'repair_states': {
        'U': {'content_rounds_by_artifact': {'lesson:U': 2}},
    }})
    client = Client([{'body_markdown': '非负整数不包括 0。'}, review_reply(issue='需要保留零。')])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *a, **k: (client, 'offline'))
    with review_override(True):
        lesson = content_stages.lesson_stage(context(tmp_path))
        assert lesson.error is None, lesson.error
        audit = content_stages.text_audit_stage(context(tmp_path, 'text_audit'))
    assert audit.execution_state.value == 'failed'
    summary = json.loads(audit.outputs[0].path.read_text())['payload']['review_outcome']
    assert summary['status'] == 'fail' and summary['rounds'] == 2
    assert len(client.calls) == 2
