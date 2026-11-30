"""Stage-level callers cannot overrule the executor's persisted evidence."""
from copy import deepcopy
from pathlib import Path

from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.core.review_mode import review_override
from test_media_code_contracts import approved_case
from test_media_code_execution import configure_stage, mock_runtime


def test_full_stage_checks_pending_disk_even_when_manifest_still_passes(tmp_path, monkeypatch):
    content, approval, request, program = approved_case()
    calls = mock_runtime(monkeypatch, program)
    dependencies = {'generation_dependency_hash': 'generation-v1', 'review_dependency_hash': 'review-v1'}
    stages, ctx = configure_stage(tmp_path, monkeypatch, content, approval, request, dependencies)
    with review_override(True):
        assert stages.figures_stage(ctx).quality_state.value == 'accepted'
        published = read_json(stages._path(ctx, 'figures'))['payload']['requests'][0]
        disk_path = stages._root(ctx) / 'media' / str(ctx.node.scope_key) / request['request_id'] / 'result.json'
        pending = deepcopy(published)
        pending.update(state='needs_review', review_dependency_hash='incompatible-review',
                       review_outcome={'status': 'unverified', 'reasons': ['审核中断']})
        pending['validation'] = {'ok': False, 'decision': 'needs_review', 'verdicts': [],
            'issues': [{'code': 'MEDIA_REVIEW_NOT_RUN', 'message': '待补审证据尚未完成'}]}
        from aiforstudy.blocks.media.validation import result_digest
        pending['validation']['result_hash'] = result_digest(pending)
        write_json_atomic(disk_path, pending)
        original = disk_path.read_bytes()
        resumed = stages.figures_stage(ctx)
    assert resumed.quality_state.value != 'accepted', 'old manifest cannot bypass pending disk evidence'
    assert disk_path.read_bytes() == original, 'incompatible pending evidence must not be rewritten'
    assert calls['generate'] == 1 and len(calls['render']) == 1


def test_full_stage_does_not_hide_corrupt_disk_candidate_behind_manifest(tmp_path, monkeypatch):
    content, approval, request, program = approved_case()
    calls = mock_runtime(monkeypatch, program)
    deps = {'generation_dependency_hash': 'g1', 'review_dependency_hash': 'r1'}
    stages, ctx = configure_stage(tmp_path, monkeypatch, content, approval, request, deps)
    with review_override(True):
        assert stages.figures_stage(ctx).quality_state.value == 'accepted'
        row = read_json(stages._path(ctx, 'figures'))['payload']['requests'][0]
        resource = Path(row['source_dir']) / row['resources'][0]['relative_path']
        resource.write_bytes(b'corrupt')
        resumed = stages.figures_stage(ctx)
        current = read_json(stages._path(ctx, 'figures'))['payload']['requests'][0]
    assert resumed.quality_state.value == 'accepted'
    assert calls['generate'] == 1
    assert len(calls['render']) == 2
    restored = Path(current['source_dir']) / current['resources'][0]['relative_path']
    assert restored.read_bytes() != b'corrupt'
    assert current['resources'] == row['resources']


def test_balanced_stage_exception_withdraws_old_pass(tmp_path, monkeypatch):
    from aiforstudy.blocks.media import validation, code_execution
    from aiforstudy.errors import ContractError
    from aiforstudy.blocks.content.review_outcome import outcome
    content, approval, request, program = approved_case()
    calls = mock_runtime(monkeypatch, program)
    original_review = validation.validate_media
    def review(*args, **kwargs):
        return {**original_review(*args, **kwargs), 'review_outcome': outcome('verified')}
    monkeypatch.setattr(validation, 'validate_media', review)
    stages, ctx = configure_stage(tmp_path, monkeypatch, content, approval, request,
                                  {'generation_dependency_hash':'g', 'review_dependency_hash':'r'})
    with review_override(True):
        stages.figures_stage(ctx)
        first = read_json(stages._path(ctx, 'figures'))['payload']['requests'][0]
        assert first['review_outcome']['status'] == 'verified'
        def broken(*args, **kwargs):
            raise ContractError('durable result cannot be recovered')
        monkeypatch.setattr(code_execution, 'execute_code', broken)
        result = stages.figures_stage(ctx)
        payload = read_json(stages._path(ctx, 'figures'))['payload']
    assert payload['requests'][0]['review_outcome']['status'] != 'verified'
    assert result.quality_state.value != 'accepted'
    assert calls['generate'] == 1
