"""Media resumes from real resource hashes without spending another code slot."""
from aiforstudy.blocks.media import validation
from aiforstudy.blocks.media.code_execution import execute_code
from aiforstudy.core.digest import digest_file
from aiforstudy.core.review_mode import review_override
from aiforstudy.errors import CapabilityError
from aiforstudy.pipeline.gateway_client import ModelCallFailed
from test_balanced_media_review import CONTENT, PROGRAM, REQUEST, Maker, Reviewer, offline_renderer, verdict


def test_capture_failure_resumes_only_review(tmp_path, monkeypatch):
    offline_renderer(monkeypatch)
    captures = []

    def capture(path, **kwargs):
        captures.append(path)
        if len(captures) == 1:
            raise CapabilityError('offline screenshot failure')
        return [{'image_path': str(path), 'image_hash': digest_file(path)}]

    monkeypatch.setattr(validation, 'capture_display', capture)
    maker, reviewer = Maker(), Reviewer([verdict('pass')])
    kwargs = dict(content=CONTENT, approval={}, out_dir=tmp_path, client=maker, reviewer=reviewer)
    with review_override(True):
        row = execute_code(REQUEST, **kwargs)
        assert row['review_outcome']['status'] == 'skipped'
        assert row['validation']['review_failure']['kind'] == 'capture'
        resumed = execute_code(REQUEST, previous=row, **kwargs)
    assert resumed['state'] == 'fulfilled'
    assert resumed['resources'] == row['resources']
    assert len(maker.calls) == len(resumed['code_attempts']) == len(reviewer.calls) == 1


def test_transport_failure_keeps_original_candidate_reservation(tmp_path, monkeypatch):
    offline_renderer(monkeypatch)
    monkeypatch.setattr(validation, 'capture_display', lambda path, **kwargs: [
        {'image_path': str(path), 'image_hash': digest_file(path)}])
    error = ModelCallFailed('连接中断', failure_kind='network')
    maker, reviewer = Maker([error, PROGRAM]), Reviewer([verdict('pass')])
    with review_override(True):
        row = execute_code(REQUEST, content=CONTENT, approval={}, out_dir=tmp_path, client=maker, reviewer=reviewer)
    assert row['state'] == 'fulfilled'
    assert len(row['code_attempts']) == 2
    assert not row['code_attempts'][0].get('generation_stopped')
