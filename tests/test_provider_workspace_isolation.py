"""Workspace-bound transports; all credentials here are disposable test fixtures."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiforstudy.core.workspace import Workspace
from aiforstudy.errors import ConfigError
from aiforstudy.providers.factory import configured_providers


def workspace(root, config):
    (root / 'config').mkdir(parents=True)
    (root / 'config/models.json').write_text(json.dumps(config))
    return Workspace(root)


def provider(ws):
    return configured_providers(SimpleNamespace(profile=SimpleNamespace(value='release')), ws).llm


def key_file(root, relative, value, name='WORKSPACE_TEST_KEY'):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{name}={value}\n')


def test_account_default_is_workspace_owned_not_user_home(tmp_path, monkeypatch):
    monkeypatch.setenv('DSH_HOME', str(tmp_path / 'unrelated-login'))
    monkeypatch.setattr(Path, 'home', lambda: pytest.fail('implicit home account lookup'))
    ws = workspace(tmp_path / 'one', {'provider': 'deepseek-account', 'roles': {'lesson': {'model': 'author'}}})
    transport = provider(ws)
    assert transport.account_home == ws.root / '.secrets/deepseek-account'
    assert transport.calls == 0


def test_account_paths_follow_role_overrides_and_workspace_not_cwd(tmp_path, monkeypatch):
    ws = workspace(tmp_path / 'one', {'provider': 'deepseek-account',
        'account_home': 'accounts/primary', 'harness_app': 'runtime/Harness.app', 'roles': {
            'lesson': {'model': 'author'},
            'judge': {'model': 'judge', 'account_home': 'accounts/reviewer', 'harness_app': 'runtime/Judge.app'}}})
    monkeypatch.chdir(tmp_path)
    routes = provider(ws)
    assert routes.for_role('lesson').account_home == ws.root / 'accounts/primary'
    assert routes.for_role('judge').account_home == ws.root / 'accounts/reviewer'
    assert Path(routes.for_role('judge').harness_app) == ws.root / 'runtime/Judge.app'
    assert routes.for_role('lesson').cache_identity != routes.for_role('judge').cache_identity


def test_direct_account_call_requires_an_explicit_account_scope(monkeypatch):
    from aiforstudy.providers.dsh_account import DshAccountTransport
    monkeypatch.setattr('subprocess.Popen', lambda *a, **k: pytest.fail('unscoped bridge started'))
    with pytest.raises(ConfigError, match='ACCOUNT_HOME_REQUIRED'):
        DshAccountTransport(model='author')(model='author', effort='high', messages=[], images=None,
                                            max_tokens=100, timeout=1)


@pytest.mark.parametrize('provider_name', ['deepseek', 'local-compatible'])
def test_relative_secret_files_and_role_overrides_belong_to_workspace(tmp_path, monkeypatch, provider_name):
    monkeypatch.delenv('WORKSPACE_TEST_KEY', raising=False)
    config = {'provider': provider_name, 'base_url': 'http://127.0.0.1:19001',
        'api_key_ref': 'env:WORKSPACE_TEST_KEY', 'secrets_file': 'credentials/default.env',
        'roles': {'lesson': {'model': 'author'}, 'judge': {'model': 'judge', 'secrets_file': 'credentials/judge.env'}}}
    first = workspace(tmp_path / 'one', config)
    second = workspace(tmp_path / 'two', config)
    for ws, label in [(first, 'one'), (second, 'two')]:
        key_file(ws.root, 'credentials/default.env', label + '-author-fixture')
        key_file(ws.root, 'credentials/judge.env', label + '-judge-fixture')
    monkeypatch.chdir(second.root)
    routes = provider(first)
    assert routes.for_role('lesson').api_key == 'one-author-fixture'
    assert routes.for_role('judge').api_key == 'one-judge-fixture'
    assert provider(second).for_role('lesson').api_key == 'two-author-fixture'


def test_explicit_standard_secret_file_does_not_fall_back_to_legacy_file(tmp_path, monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    ws = workspace(tmp_path / 'one', {'provider': 'deepseek', 'api_key_ref': 'env:DEEPSEEK_API_KEY',
        'secrets_file': 'credentials/missing.env', 'roles': {'lesson': {'model': 'author'}}})
    key_file(ws.root, '.secrets/deepseek.env', 'unrelated-fixture', 'DEEPSEEK_API_KEY')
    with pytest.raises(ConfigError, match='credential'):
        provider(ws)


@pytest.mark.parametrize('environment', ['environment-fixture', '   '])
def test_explicit_secret_file_preserves_nonempty_environment_priority(tmp_path, monkeypatch, environment):
    monkeypatch.setenv('WORKSPACE_TEST_KEY', environment)
    ws = workspace(tmp_path / 'one', {'provider': 'deepseek', 'api_key_ref': 'env:WORKSPACE_TEST_KEY',
        'secrets_file': 'credentials/custom.env', 'roles': {'lesson': {'model': 'author'}}})
    key_file(ws.root, 'credentials/custom.env', 'file-fixture')
    assert provider(ws).api_key == ('environment-fixture' if environment.strip() else 'file-fixture')


@pytest.mark.parametrize('provider_name', ['deepseek', 'local-compatible', 'deepseek-account'])
def test_transport_identity_isolated_between_workspaces_without_secret_values(tmp_path, monkeypatch, provider_name):
    monkeypatch.setenv('WORKSPACE_TEST_KEY', 'private-fixture-not-an-identity')
    config = {'provider': provider_name, 'api_key_ref': 'env:WORKSPACE_TEST_KEY',
        'base_url': 'http://127.0.0.1:19001', 'roles': {'lesson': {'model': 'same'}}}
    one = provider(workspace(tmp_path / 'one', config))
    two = provider(workspace(tmp_path / 'two', config))
    assert one.cache_identity != two.cache_identity
    assert 'private-fixture' not in json.dumps(one.cache_identity)
    assert 'private-fixture' not in repr(one)


def test_switching_explicit_credential_reference_invalidates_identity(tmp_path, monkeypatch):
    monkeypatch.setenv('WORKSPACE_TEST_KEY', 'one-fixture')
    monkeypatch.setenv('WORKSPACE_OTHER_KEY', 'two-fixture')
    config = {'provider': 'deepseek', 'api_key_ref': 'env:WORKSPACE_TEST_KEY',
              'roles': {'lesson': {'model': 'same'}}}
    ws = workspace(tmp_path / 'one', config)
    one = provider(ws)
    config['api_key_ref'] = 'env:WORKSPACE_OTHER_KEY'
    (ws.config / 'models.json').write_text(json.dumps(config))
    two = provider(ws)
    assert one.cache_identity != two.cache_identity


def test_shared_gateway_cache_cannot_replay_another_workspace_account(tmp_path, monkeypatch):
    from aiforstudy.pipeline.execution_control import ExecutionControl
    from aiforstudy.providers.gateway import Gateway, CallRequest
    from aiforstudy.providers.local_compatible import LocalCompatibleTransport
    monkeypatch.setattr(LocalCompatibleTransport, '__call__',
        lambda self, **kw: ('{"offline":true}', {}))
    config = {'provider': 'local-compatible', 'base_url': 'http://127.0.0.1:19001',
              'roles': {'lesson': {'model': 'same', 'max_tokens': 100}}}
    request = CallRequest(role='lesson', messages=[{'role': 'user', 'content': 'same'}],
                          unit_key='CH01-S01', stage='content')
    results = []
    for name in ['one', 'two']:
        ws = workspace(tmp_path / name, config)
        control = ExecutionControl(); control.bind(ws.root / 'execution.json', run_id=name)
        gateway = Gateway(transport=provider(ws), roles=config['roles'], control=control,
                          book_id='same-book', cache_dir=tmp_path / 'shared-cache')
        result = gateway.call(request)
        assert result.ok and not result.cached
        assert result.payload == {'offline': True}
        assert gateway.call(request).cached
        results.append(result.fingerprint)
    assert results[0] != results[1]
