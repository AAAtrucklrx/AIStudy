import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

import pytest
from aiforstudy.errors import ConfigError, ContractError
from aiforstudy.core import review_mode as policy


def test_run_review_setting_is_pinned_and_restored(tmp_path):
    (tmp_path / 'config').mkdir()
    path = tmp_path / 'config/review_mode.json'
    path.write_text(json.dumps({'review': False}))
    with policy.review_override(policy.review_enabled(tmp_path)):
        path.write_text(json.dumps({'review': True}))
        assert not policy.review_enabled(tmp_path)
        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(copy_context().run, policy.review_enabled).result() is False
        with policy.review_override(True):
            assert policy.review_enabled()
        assert not policy.review_enabled()
    assert policy.review_enabled(tmp_path)


def test_review_configuration_rejects_old_modes(tmp_path):
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config/review_mode.json').write_text('{"mode": "balanced"}')
    with pytest.raises(ConfigError, match='review'):
        policy.review_enabled(tmp_path)


@pytest.mark.parametrize('enabled', [True, False])
def test_json_contract_runs_with_review_enabled_or_disabled(enabled):
    from aiforstudy.blocks.content.json_only import normalize_author_output
    source = {'unit_id': 'host-unit', 'book_id': 'host-book', 'original_sha256': 'host-hash'}
    content = {'unit_id': 'other', 'book_id': 'other', 'original_sha256': 'other', 'body_markdown': '简短正文'}
    with policy.review_override(enabled):
        result = normalize_author_output({'content': content}, source)
        assert {k: result['content'][k] for k in source} == source
        assert result['content']['examples'] == []
        with pytest.raises(ContractError, match='requests'):
            normalize_author_output({'content': content, 'media_requirements': {'requests': {}}}, source)
