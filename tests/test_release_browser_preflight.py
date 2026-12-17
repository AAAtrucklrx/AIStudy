"""Exercise the release preflight before the first graph (including cold preparation)."""
import pytest
from dataclasses import replace

from aiforstudy.contracts.enums import Goal, PreparePolicy, Profile
from aiforstudy.core.jsonio import write_json_atomic
from aiforstudy.pipeline import engine
from aiforstudy.pipeline.services import Providers
from aiforstudy.pipeline.state import RunStore, book_runs_root
from aiforstudy.providers.capabilities import Capabilities, Capability
from support.preparation_book import _mini_book, _request


class Dispatched(Exception):
    """Stop at the scheduler boundary. These tests never dispatch a model request."""


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    def other_probes(workspace, *, include_browser):
        assert not include_browser
        return Capabilities()

    monkeypatch.setattr(engine, 'probe', other_probes)
    return _mini_book(tmp_path)


def sandbox(available):
    return Capability('sandbox:chromium', 'sandbox', available,
                      'test sandbox available' if available else 'No usable sandbox')


@pytest.mark.parametrize('until', [None, 'media', 'interaction', 'build'])
def test_cold_release_blocks_before_any_stage(workspace, monkeypatch, until):
    request = replace(_request('mini-book'), prepare_policy=PreparePolicy.REFRESH)
    app = engine.build_engine(request, workspace, providers=Providers(), until=until)
    assert app.plan.resolved_scope is None
    monkeypatch.setattr(engine, 'probe_chromium_sandbox', lambda ws: sandbox(False))
    monkeypatch.setattr(engine.Runner, 'run', lambda self: pytest.fail('stage dispatched'))

    result, store = engine.execute(app)
    assert result.status == store.load_state()['status'] == 'blocked'
    assert result.exit_code == 2 and result.failure_stage == 'preflight'
    assert 'sandbox:chromium' in result.recovery_hint and 'No usable sandbox' in result.recovery_hint
    assert store.load_state()['stop_reason'] == result.recovery_hint
    assert not store.node_states() and not store.usage_path.exists()


@pytest.mark.parametrize(('profile', 'goal', 'until', 'review', 'expected'), [
    (Profile.RELEASE, Goal.DELIVER, 'media', True, 1),
    (Profile.RELEASE, Goal.DELIVER, None, False, 0),
    (Profile.RELEASE, Goal.DELIVER, 'lesson', True, 0),
    (Profile.RELEASE, Goal.DELIVER, 'prepare', True, 0),
    (Profile.RELEASE, Goal.PREPARE, None, True, 0),
    (Profile.SMOKE, Goal.DELIVER, None, True, 0),
    (Profile.REPLAY, Goal.DELIVER, None, True, 0),
])
def test_only_reviewed_release_reaching_media_probes_the_browser(
        workspace, monkeypatch, profile, goal, until, review, expected):
    write_json_atomic(workspace.config / 'review_mode.json', {'review': review})
    calls = []

    def probe(ws):
        calls.append(ws)
        return sandbox(True)

    def dispatch(self):
        raise Dispatched()

    monkeypatch.setattr(engine, 'probe_chromium_sandbox', probe)
    monkeypatch.setattr(engine.Runner, 'run', dispatch)
    request = _request('mini-book', profile=profile, goal=goal)
    with pytest.raises(Dispatched):
        engine.run_request(request, workspace, until=until, providers=Providers())
    assert calls == [workspace] * expected


def test_resume_uses_recorded_review_setting_before_dispatch(workspace, monkeypatch):
    request = _request('mini-book')
    app = engine.build_engine(request, workspace, providers=Providers())
    store = RunStore.create(book_runs_root(workspace.root, request.book_id),
                            request, app.plan, control=app.services.control)
    store.set_status('interrupted', review_enabled=True)
    journal = store.root / 'execution.json'
    original_budget = journal.read_bytes()
    write_json_atomic(workspace.config / 'review_mode.json', {'review': False})
    monkeypatch.setattr(engine, 'probe_chromium_sandbox', lambda ws: sandbox(False))
    monkeypatch.setattr(engine.Runner, 'run', lambda self: pytest.fail('stage dispatched'))

    result, _, _ = engine.resume_request(request, store.run_id, workspace, providers=Providers())
    assert result.status == 'blocked' and result.review_enabled
    assert journal.read_bytes() == original_budget


def test_restored_browser_clears_stop_reason_on_resume(tmp_path, monkeypatch):
    from support.runner_v5 import TeachingTransport, setup_book, _request as unit_request

    workspace = setup_book(tmp_path)
    request = unit_request()
    transport = TeachingTransport()
    providers = Providers(llm=transport)
    monkeypatch.setattr(engine, 'probe_chromium_sandbox', lambda ws: sandbox(False))
    blocked, store, _ = engine.run_request(request, workspace, providers=providers, until='media')
    assert blocked.status == 'blocked' and not transport.calls
    assert 'No usable sandbox' in store.load_state()['stop_reason']

    monkeypatch.setattr(engine, 'probe_chromium_sandbox', lambda ws: sandbox(True))
    resumed, store, _ = engine.resume_request(request, store.run_id, workspace,
                                              providers=providers, until='media')
    assert resumed.status == 'succeeded', resumed.recovery_hint
    assert transport.author_calls == 1 and not store.load_state()['stop_reason']
