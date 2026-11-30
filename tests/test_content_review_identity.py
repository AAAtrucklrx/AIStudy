"""A changed reviewer must not replay an earlier unit's passing verdict."""
import json

import pytest

from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.core.review_mode import review_mode
from aiforstudy.pipeline import content_stages as stages, stage_io
from aiforstudy.blocks.content import prompt
from test_balanced_content_review import Client
from test_content_generation_v3 import context


@pytest.mark.parametrize('change', ['model', 'effort', 'endpoint', 'prompt'])
def test_changed_review_identity_rechecks_without_reauthoring(tmp_path, monkeypatch, change):
    author = Client([{'body_markdown': '先说明对象，再展开计算。'}])
    old = Client([{'verdicts': [{'status': 'pass', 'reason': '旧审核通过。'}]}])
    new = Client([{'verdicts': [{'status': 'fail', 'reason': '新审核指出必要条件缺失。'}]}])
    selected = {'reviewer': old}
    monkeypatch.setattr(stage_io, '_gateway_client', lambda ctx, role, **kw:
                        (author if role == 'lesson' else selected['reviewer'], 'offline'))
    config = {'roles': {'text_judge': {'provider': 'offline', 'model': 'judge-A',
                                     'effort': 'low', 'base_url': 'http://127.0.0.1:1/a'}}}
    write_json_atomic(tmp_path / 'config/models.json', config)
    with review_mode('balanced'):
        assert stages.lesson_stage(context(tmp_path)).execution_state.value == 'succeeded'
        assert stages.text_audit_stage(context(tmp_path, 'text_audit')).quality_state.value == 'accepted'
        history = {str(p): p.read_bytes() for p in
                   (tmp_path / 'work/products/content/U/review-journals').glob('*.json')}
        selected['reviewer'] = new
        if change == 'prompt':
            original = prompt.build_content_messages
            def changed(*args, **kwargs):
                messages = original(*args, **kwargs)
                messages[0]['content'] += '\n本次审核必须进一步核对量词条件。'
                return messages
            monkeypatch.setattr(prompt, 'build_content_messages', changed)
        else:
            key = {'model': 'model', 'effort': 'effort', 'endpoint': 'base_url'}[change]
            config['roles']['text_judge'][key] = {
                'model': 'judge-B', 'effort': 'high', 'endpoint': 'http://127.0.0.1:1/b'}[change]
            write_json_atomic(tmp_path / 'config/models.json', config)
        result = stages.text_audit_stage(context(tmp_path, 'text_audit'))
        receipt = read_json(tmp_path / 'work/products/text_audit/U.json')['payload']
        assert len(new.calls) == 1, 'changed review identity must reach the reviewer'
        assert result.quality_state.value == 'needs_review'
        assert receipt['review_outcome']['status'] == 'known_error'
        assert receipt['check_reports'][0]['verdicts'][0]['reason'] == '新审核指出必要条件缺失。'
        assert result.repair_requests, 'new rejection must reach existing content repair flow'
        replay = stages.text_audit_stage(context(tmp_path, 'text_audit'))
        assert replay.quality_state.value == 'needs_review'
        assert len(new.calls) == 1, 'same review identity retains its finite journal'
    assert len(author.calls) == 1
    assert all(__import__('pathlib').Path(path).read_bytes() == data for path, data in history.items())


def test_review_unknown_replaces_old_pass_without_issuing_content_repair(tmp_path, monkeypatch):
    author = Client([{'body_markdown': '先说明对象，再展开计算。'}])
    reviewer = Client([{'verdicts': [{'status': 'pass', 'reason': '旧审核通过。'}]},
                       {'verdicts': [{'status': 'unknown', 'reason': '当前依据不足。'}]}])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda ctx, role, **kw:
                        (author if role == 'lesson' else reviewer, 'offline'))
    config = {'roles': {'text_judge': {'model': 'A'}}}
    write_json_atomic(tmp_path / 'config/models.json', config)
    with review_mode('balanced'):
        stages.lesson_stage(context(tmp_path))
        stages.text_audit_stage(context(tmp_path, 'text_audit'))
        config['roles']['text_judge']['model'] = 'B'
        write_json_atomic(tmp_path / 'config/models.json', config)
        result = stages.text_audit_stage(context(tmp_path, 'text_audit'))
    receipt = read_json(tmp_path / 'work/products/text_audit/U.json')['payload']
    assert len(reviewer.calls) == 2
    assert receipt['review_outcome']['status'] == 'unverified'
    assert result.quality_state.value == 'needs_review'
    assert not result.repair_requests
