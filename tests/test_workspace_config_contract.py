"""Shipped configuration is declarative, internally consistent, and has no books."""
import json
from pathlib import Path

from aiforstudy.core.workspace import Workspace
from aiforstudy.core.review_mode import configured_review_mode
from aiforstudy.providers.factory import configured_providers

ROOT = Path(__file__).resolve().parents[1]


def test_all_shipped_json_and_capability_references_are_valid():
    configs = {path.name:json.loads(path.read_text(encoding='utf-8')) for path in (ROOT/'config').glob('*.json')}
    assert len(configs) >= 9 and all(isinstance(v,dict) for v in configs.values())
    caps = configs['capabilities.json']
    names = {prefix+name for section,prefix in (
        ('python','python:'),('binaries','bin:'),('python_envs','env:'),
        ('fonts','font:'),('sandboxes','sandbox:'),('figure_backends','figure:'),
        ('render_backends','render:')) for name in caps.get(section,{})}
    groups = [*caps['figure_backends'].values(),*caps['render_backends'].values(),caps['browser_acceptance']]
    assert all(set(group.get('requires',())) <= names for group in groups)
    worker = ROOT / caps['render_environment']['worker_dir']
    assert (worker/'policy.py').is_file()
    assert configs['books.json']['books'] == {}
    assert configured_review_mode(Workspace(ROOT)) == 'balanced'
    assert configs['narration.json']['enabled'] is True
    assert configs['narration.json']['backend'] == 'local-qwen'
    assert configs['narration-local.example.json']['backend'] == 'local-cache'
    assert 'Replace' in configs['narration-local.example.json']['identity']['note']


def test_default_providers_use_declared_roles_and_workspace_account_without_calling():
    from support.book_factory import _request
    providers = configured_providers(_request(),Workspace(ROOT))
    config = json.loads((ROOT/'config/models.json').read_text())
    assert config['provider'] == 'deepseek-account'
    assert config['account_home'] == '.secrets/deepseek-account'
    # Factory construction is read-only and sends no model request.
    for role,transport in providers.llm.transports.items():
        assert transport.model == config['roles'][role]['model']
        assert transport.workspace_root == ROOT
        assert transport.account_home == ROOT/'.secrets/deepseek-account'
    assert config['roles']['figures']['model'] == 'deepseek-flash'
    assert config['roles']['text_judge']['model'] == 'deepseek-v4-pro'
    assert config['roles']['judge']['max_tokens'] == 393216
