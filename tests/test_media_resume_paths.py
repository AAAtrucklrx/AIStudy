"""Copied runs must resume only local evidence and the original finite slots."""
from copy import deepcopy
from pathlib import Path
import shutil

import pytest

from aiforstudy.blocks.media import validation
from aiforstudy.blocks.media.code_execution import execute_code
from aiforstudy.core.digest import digest_file
from aiforstudy.core.jsonio import write_json_atomic
from aiforstudy.core.resource_files import resource_run_root
from aiforstudy.core.review_mode import review_override
from test_media_code_contracts import approved_case
from test_media_code_execution import mock_runtime


def snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes()
            for path in root.rglob('*') if path.is_file()}


def pending_draft(tmp_path, monkeypatch):
    content, approval, request, program = approved_case('animation')
    calls = mock_runtime(monkeypatch, program)
    review = validation.validate_media

    def initially_pending(*args, **kwargs):
        report = review(*args, **kwargs)
        if calls['review'] == 1:
            report.update(ok=False, decision='needs_review',
                issues=[{'code': 'MEDIA_REVIEW_NOT_RUN', 'message': 'offline interrupted review'}],
                review_failure={'kind': 'timeout'})
        return report

    monkeypatch.setattr(validation, 'validate_media', initially_pending)
    original, copied = tmp_path/'original', tmp_path/'copied'
    relative = Path('work/media/U/R')
    kwargs = dict(content=content, approval=approval, client=object(), reviewer=object())
    with review_override(True), resource_run_root(original):
        row = execute_code(request, out_dir=original/relative, **kwargs)
    assert row['state'] == 'needs_review' and row['render_profile'] == 'draft'
    shutil.copytree(original, copied)
    return request, kwargs, row, calls, original, copied, relative


def test_copied_pending_draft_review_and_final_render_leave_original_untouched(tmp_path, monkeypatch):
    request, kwargs, old, calls, original, copied, relative = pending_draft(tmp_path, monkeypatch)
    before = snapshot(original)
    with review_override(True), resource_run_root(copied):
        resumed = execute_code(request, previous=old, out_dir=copied/relative,
                               evidence_only=True, **kwargs)
    assert snapshot(original) == before
    assert resumed['state'] == 'fulfilled' and resumed['render_profile'] == 'final'
    assert Path(resumed['source_dir']).is_relative_to(copied)
    attempt = Path(resumed['code_attempts'][0]['directory'])
    assert attempt.is_relative_to(copied) and (attempt/'resumed-validation.json').is_file()
    assert len(resumed['code_attempts']) == 1
    assert calls == {'generate': 1, 'render': ['draft', 'final'], 'review': 3}


def test_copied_pending_full_review_cannot_bypass_coordinator_budget(tmp_path, monkeypatch):
    from aiforstudy.pipeline.media_stages import _pending_protocol_review
    request, kwargs, old, calls, original, copied, relative = pending_draft(tmp_path, monkeypatch)
    before = snapshot(original)
    with review_override(True), resource_run_root(copied):
        for _ in range(2):
            resumed = execute_code(request, previous=old, out_dir=copied/relative, **kwargs)
            assert _pending_protocol_review(resumed)
    assert calls == {'generate': 1, 'render': ['draft'], 'review': 1}
    assert snapshot(original) == before
    assert Path(resumed['source_dir']).is_relative_to(copied)


def test_copied_empty_response_resumes_original_slot_and_only_local_journal(tmp_path, monkeypatch):
    from aiforstudy.blocks.media import code_generation
    content, approval, request, program = approved_case()
    calls = mock_runtime(monkeypatch, program)
    generate = code_generation.generate_media_code

    def stopped(*args, correction_journal, **kwargs):
        write_json_atomic(correction_journal, {'offline': 'reserved original request'})
        error = RuntimeError('offline empty response')
        error.generation_stopped = True
        error.failure_kind = 'empty_response'
        raise error

    monkeypatch.setattr(code_generation, 'generate_media_code', stopped)
    original, copied = tmp_path/'original', tmp_path/'copied'
    relative = Path('work/media/U/R')
    kwargs = dict(content=content, approval=approval, client=object(), reviewer=object())
    with review_override(False), resource_run_root(original):
        old = execute_code(request, out_dir=original/relative, **kwargs)
    shutil.copytree(original, copied)
    before = snapshot(original)
    monkeypatch.setattr(code_generation, 'generate_media_code', generate)
    with review_override(False), resource_run_root(copied):
        resumed = execute_code(request, out_dir=copied/relative, previous=old, **kwargs)
    assert snapshot(original) == before
    attempt = Path(resumed['code_attempts'][0]['directory'])
    assert (attempt/'code-corrections.empty-response.json').is_file()
    assert not (attempt/'code-corrections.json').exists()
    assert len(resumed['code_attempts']) == 1 and resumed['code_attempts'][0]['resumed_regeneration']
    assert calls['generate'] == 1


@pytest.mark.parametrize('local_bytes', [b'offline frame', None, b'changed frame'])
def test_resumed_feedback_never_reads_old_run_frame(tmp_path, local_bytes):
    from aiforstudy.blocks.media.code_execution import _feedback
    from aiforstudy.errors import ContractError
    original, copied = tmp_path/'original', tmp_path/'copied'
    relative = Path('work/media/U/R/.validation/display.png')
    old = original/relative
    old.parent.mkdir(parents=True)
    old.write_bytes(b'offline frame')
    local = copied/relative
    if local_bytes is not None:
        local.parent.mkdir(parents=True)
        local.write_bytes(local_bytes)
    row = {'request': {'acceptance_criteria': []}, 'validation': {'evidence_catalog': {
        'frame:1': {'kind': 'rendered_frame', 'path': str(old), 'sha256': digest_file(old)}}}}
    with review_override(True), resource_run_root(copied):
        if local_bytes == b'offline frame':
            assert _feedback(row)['images'] == [str(local)]
        else:
            with pytest.raises(ContractError):
                _feedback(row)


@pytest.mark.parametrize('crash_projection', [False, True])
@pytest.mark.parametrize('changed_review', [False, True])
def test_copied_balanced_incomplete_review_retains_identity_policy(tmp_path, monkeypatch, crash_projection, changed_review):
    from PIL import Image
    from test_balanced_media_review import Reviewer, verdict
    from aiforstudy.errors import CapabilityError
    content, approval, request, program = approved_case()
    real_validate = validation.validate_media
    calls = mock_runtime(monkeypatch, program)
    monkeypatch.setattr(validation, 'validate_media', real_validate)

    def capture(path, *, out_dir, **kwargs):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        image = out_dir/'display.png'
        Image.new('RGB', (20, 20), 'navy').save(image)
        return [{'image_path': str(image), 'image_hash': digest_file(image), 'profile_id': 'desktop'}]

    monkeypatch.setattr(validation, 'capture_display', capture)
    reviewer = Reviewer([TimeoutError('offline reservation'), verdict('pass')])
    original, copied = tmp_path/'original', tmp_path/'copied'
    relative = Path('work/media/U/R')
    kwargs = dict(content=content, approval=approval, client=object(), reviewer=reviewer)
    with review_override(True), resource_run_root(original):
        old = execute_code(request, out_dir=original/relative, **kwargs)
    assert old['validation']['ok'] is None and len(reviewer.calls) == 1
    if crash_projection:
        # A dispatch crash can leave only the pre-dispatch pending projection;
        # the correction reservation still exists beside the rendered pixels.
        old['validation']['evidence_catalog'] = {}
        old['validation']['review_failure'] = {'kind': 'cancelled'}
        write_json_atomic(original/relative/'result.json', old)
    shutil.copytree(original, copied)
    journals = {path.relative_to(copied): path.read_bytes()
                for path in copied.rglob('review-corrections-*.json')}
    before = snapshot(original)
    with review_override(True), resource_run_root(copied):
        if changed_review:
            resumed = execute_code(request, out_dir=copied/relative, previous=old,
                dependencies={'review_dependency_hash': 'review-v2'}, **kwargs)
            assert resumed['state'] == 'fulfilled' and len(resumed['code_attempts']) == 1
        else:
            for _ in range(2):
                with pytest.raises(CapabilityError, match='迁移|原审核|日志'):
                    execute_code(request, out_dir=copied/relative, previous=old, **kwargs)
    assert len(reviewer.calls) == (2 if changed_review else 1)
    assert snapshot(original) == before
    after_journals = {path.relative_to(copied): path.read_bytes()
                     for path in copied.rglob('review-corrections-*.json')}
    assert all(after_journals.get(path) == raw for path, raw in journals.items())
    assert len(after_journals) == len(journals) + int(changed_review)
    assert calls['generate'] == 1
