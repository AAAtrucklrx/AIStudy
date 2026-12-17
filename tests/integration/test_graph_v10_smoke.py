"""The public CLI follows the same seven stages from planning to preview."""
import json
from pathlib import Path

from test_m1_cli_offline import run

STAGES = ['parse', 'prepare', 'lesson', 'media', 'interaction', 'chapter_summary', 'build']


def cli(workspace, *args):
    proc = run(['--workspace', str(workspace.root), *args, '--json'], workspace.root)
    assert proc.returncode == 0, proc.stdout.decode()
    return json.loads(proc.stdout)


def test_plan_run_resume_preview(tmp_path):
    from support.preparation_book import _mini_book

    ws = _mini_book(tmp_path)
    selection = ['--book', 'mini-book', '--all', '--profile', 'smoke']
    graph = cli(ws, 'plan', *selection)['graph']
    assert graph['graph_version'] == '11.0'
    assert list(dict.fromkeys(node.split(':')[0] for node in graph['order'])) == STAGES
    first = cli(ws, 'run', *selection)
    assert first['status'] == 'succeeded'
    assert first['scope_accepted'] is False
    assert first['release_ready'] is False
    assert first['review_status'] == 'not_run'
    run_id = first['run_id']
    run_dir = Path(first['run_dir'])
    before = json.loads((run_dir / 'state.json').read_text())['nodes']
    assert before['chapter_summary:CH01']['quality_state'] == 'not_checked'
    chapter = run_dir / 'work/legacy/render/CH01/data/data.js'
    assert '本章实战小结' in chapter.read_text()
    resumed = cli(ws, 'resume', '--run', run_id)
    assert resumed['execution_counts'] == {'cached': len(graph['order'])}
    after = json.loads((run_dir / 'state.json').read_text())['nodes']
    assert {key: row['attempt'] for key, row in before.items()} == {
        key: row['attempt'] for key, row in after.items()}
    assert first['preview_available'] and resumed['preview_available']
    preview = cli(ws, 'preview', '--run', run_id, '--units', 'CH01-S01')
    assert preview['preview_only'] is True
    assert preview['units'] == ['CH01-S01']
    assert (Path(preview['output_dir']) / 'index.html').is_file()


def test_default_registry_runs_production_stages_with_offline_model(tmp_path):
    from aiforstudy.contracts.enums import ExecutionState
    from aiforstudy.core.jsonio import read_json
    from support.runner_v5 import run_book, UNIT

    result, store, engine, transport = run_book(tmp_path, until=None)
    assert not result.failed_nodes and not result.blocked_nodes, read_json(store.state_path)['nodes']
    states = store.node_states()
    # A single --units run never needs a chapter recap.
    assert list(dict.fromkeys(node.stage for node in engine.graph.nodes)) == [
        stage for stage in STAGES if stage != 'chapter_summary']
    assert states[f'lesson:{UNIT}'].quality_state.value == 'accepted'
    assert states[f'interaction:{UNIT}'].execution_state is ExecutionState.NOT_APPLICABLE
    assert transport.author_calls == transport.review_calls == 1
    receipt = read_json(store.work / 'products/build/build.json')['payload']
    assert receipt['stage_receipts']['CH01']['rendered_units'] == [UNIT]
    assert receipt['preview_available'] and not receipt['formally_published']
    assert receipt['offline_acceptance']['checks'][0]['name'] == 'browser-execution'


def test_workbench_import_cold_plan_progress_and_preview(tmp_path):
    from threading import Thread
    from urllib.request import urlopen

    from aiforstudy.core.workspace import Workspace
    from aiforstudy.ui.server import ControlServer
    from support.preparation_book import _copy_config, _write_registry

    _copy_config(tmp_path)
    _write_registry(tmp_path, {})
    server = ControlServer(Workspace(tmp_path), port=0)
    http = server.make_server()
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f'http://127.0.0.1:{http.server_port}/') as response:
            assert b'plan-summary' in response.read()
        server.api_import({'name': 'New.pdf', 'content_base64': 'JVBERi1sb2NhbA=='})
        book = server.api_books()['books'][0]['book_id']
        request = {'book_id': book, 'selectors': {'kind': 'all'}, 'profile': 'smoke'}
        release_plan = server.api_plan(dict(request, profile='release'))
        assert release_plan['graph']['stages'] == STAGES
        plan = server.api_plan(request)
        assert plan['graph']['stages'] == STAGES
        assert plan['graph']['order'] == ['parse', 'prepare']
        assert plan['target_count'] is None
        started = server.api_start(request)
        run_id = started['run_id']
        task = server.state.tasks[run_id]
        task.thread.join(timeout=25)
        assert not task.thread.is_alive()
        state = server.api_run(run_id)
        assert state['status'] == 'succeeded', state
        assert [row['stage'] for group in state['progress'].values() for row in group['nodes']] == STAGES
        assert all(group['completed'] == group['total'] for group in state['progress'].values())
        with urlopen(f"http://127.0.0.1:{http.server_port}{state['previews'][0]['url']}") as response:
            assert response.status == 200
        path = server._artifact_file(book, run_id, 'CH01', 'data/data.js')
        assert path and '合成测试单元' in path.read_text()
        assert not (tmp_path / 'data/books' / book / 'prepared/current.json').exists()
        assert server.api_resume(run_id, {})['resumed']
        task = server.state.tasks[run_id]
        task.thread.join(timeout=25)
        assert not task.thread.is_alive()
        assert {node['execution_state'] for node in server.api_run(run_id)['nodes'].values()} == {'cached'}
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)


def test_resume_rejects_earlier_graph_without_writing(tmp_path):
    from aiforstudy.core.jsonio import read_json, write_json_atomic
    from aiforstudy.ui.server import ControlServer
    from aiforstudy.errors import ContractError
    from support.preparation_book import _mini_book
    import pytest

    ws = _mini_book(tmp_path)
    selection = ['--book', 'mini-book', '--all', '--profile', 'smoke', '--until', 'lesson']
    first = cli(ws, 'run', *selection)
    run_dir = Path(first['run_dir'])
    state_path = run_dir / 'state.json'
    state = read_json(state_path)
    server = ControlServer(ws)
    for version in ('10.0', '9.0', '7.0', '5.0', '4.0', '3.0', None):
        historical = dict(state, graph_version=version)
        write_json_atomic(state_path, historical)
        before = {path: path.read_bytes() for path in run_dir.rglob('*') if path.is_file()}
        proc = run(['--workspace', str(ws.root), 'resume', '--run', first['run_id']], ws.root)
        assert proc.returncode == 2
        assert ('11.0' if version else 'graph_version') in proc.stdout.decode()
        assert server.api_run(first['run_id'])['resume_allowed'] is False
        with pytest.raises(ContractError, match='11.0|graph_version'):
            server.api_resume(first['run_id'], {})
        assert before == {path: path.read_bytes() for path in run_dir.rglob('*') if path.is_file()}
