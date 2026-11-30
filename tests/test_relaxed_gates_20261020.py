"""用户 2026-10-20 定的放宽：只有正文显示严格，其他技术检查记警告、不拦运行。"""
from types import SimpleNamespace

def test_lesson_only_blocks_units_with_ambiguous_source(tmp_path):
    from aiforstudy.core.jsonio import write_json_atomic
    from aiforstudy.pipeline import content_stages as stage
    products = tmp_path / 'work' / 'products'
    write_json_atomic(products / 'structure' / 'structure.json', {'payload': {'blocked_units': ['CH02-S03']}})
    ctx = SimpleNamespace(node=SimpleNamespace(stage='lesson', scope_key='CH02-S03'),
                          services=SimpleNamespace(cancel=SimpleNamespace(checkpoint=lambda: None)))
    stage_io = stage._t()
    original = stage_io._store_root
    stage_io._store_root = lambda _ctx: tmp_path / 'work'
    try:
        result = stage.lesson_stage(ctx)
        assert result.execution_state.value == 'blocked' and '歧义' in result.error['reason']
        assert stage._structure_blocked_units(SimpleNamespace(node=SimpleNamespace(scope_key='CH02-S04'))) == {'CH02-S03'}
    finally:
        stage_io._store_root = original


def test_text_review_transport_failure_is_recorded_unverified_and_rerun_on_resume(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / 'integration'))
    from test_balanced_content_pipeline import Client, artifact, context
    from aiforstudy.core.review_mode import review_override
    from aiforstudy.pipeline import content_stages as stage, stage_io
    from aiforstudy.pipeline.gateway_client import ModelCallFailed
    client = Client([{'body_markdown': '正文可读。'}, ModelCallFailed('IncompleteRead', failure_kind='network')])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *a, **k: (client, 'offline'))
    with review_override(True):
        stage.lesson_stage(context(tmp_path))
        result = stage.text_audit_stage(context(tmp_path, 'text_audit'))
    assert result.execution_state.value == 'succeeded' and result.quality_state.value == 'needs_review'
    assert [f['code'] for f in result.findings] == ['REVIEW_INCOMPLETE']
    assert artifact(tmp_path)['review_outcome']['status'] == 'unverified'
    assert artifact(tmp_path)['review_failure']['kind'] == 'network'
