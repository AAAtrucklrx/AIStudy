"""Entry points must retain their selected workspace in foreign/long-lived hosts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from aiforstudy.core.workspace import Workspace, open_workspace

ROOT = Path(__file__).resolve().parents[1]


def make_workspace(root, title):
    (root / 'config').mkdir(parents=True)
    (root / 'config/books.json').write_text(json.dumps({'books': {'same-book': {
        'title': title, 'parse': 'book/parse', 'lessons': 'book/lessons', 'audit': 'book/audit',
    }}}), encoding='utf-8')
    return root


def launcher_fixture(tmp_path):
    root = tmp_path / 'package with spaces'
    root.mkdir()
    shutil.copy2(ROOT / 'aifs', root / 'aifs')
    main = root / 'src/aiforstudy/__main__.py'
    main.parent.mkdir(parents=True)
    # Observe the launch boundary without importing optional production dependencies.
    main.write_text('import json,os,sys;print(json.dumps(dict(argv=sys.argv[1:],'
                    'pythonpath=os.environ.get("PYTHONPATH"),'
                    'workspace_env=os.environ.get("AIFORSTUDY_WORKSPACE"))))')
    (main.parent / '__init__.py').touch()
    return root


def launch(root, cwd, *args, **env_overrides):
    env = dict(os.environ)
    env.pop('AIFORSTUDY_PYTHON', None)
    env.update(env_overrides)
    return subprocess.run(['sh', str(root / 'aifs'), *args], cwd=cwd, env=env,
                          text=True, capture_output=True, timeout=30)


def install_python(path):
    path.parent.mkdir(parents=True)
    path.symlink_to(sys.executable)


def test_source_launcher_prefers_its_own_runtime_not_parent(tmp_path):
    root = launcher_fixture(tmp_path)
    install_python(root / '.venv-linux/bin/python')
    parent_python = tmp_path / '.venv-linux/bin/python'
    parent_python.parent.mkdir(parents=True)
    parent_python.write_text('#!/bin/sh\nprintf "WRONG_PARENT_RUNTIME\\n"\nexit 73\n')
    parent_python.chmod(0o755)
    result = launch(root, tmp_path, 'books', '--json')
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['argv'] == ['--workspace', str(root), 'books', '--json']


def test_source_launcher_missing_own_runtime_refuses_existing_parent(tmp_path):
    root = launcher_fixture(tmp_path)
    install_python(tmp_path / '.venv-linux/bin/python')
    result = launch(root, tmp_path, 'books')
    assert result.returncode == 2, result.stdout + result.stderr
    assert str(root / '.venv-linux/bin/python') in result.stderr


def test_source_launcher_clears_old_search_path_and_workspace_env(tmp_path):
    root = launcher_fixture(tmp_path)
    result = launch(root, tmp_path, 'books', AIFORSTUDY_PYTHON=sys.executable,
                    PYTHONPATH=str(tmp_path / 'old-code'),
                    AIFORSTUDY_WORKSPACE=str(tmp_path / 'old-workspace'))
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)
    assert observed['pythonpath'] == os.pathsep.join([str(root / 'src'), str(root)])
    assert observed['workspace_env'] is None


def test_source_launcher_does_not_import_same_named_package_from_callers_cwd(tmp_path):
    root = launcher_fixture(tmp_path)
    old = tmp_path / 'aiforstudy'
    old.mkdir()
    (old / '__init__.py').touch()
    (old / '__main__.py').write_text('raise SystemExit("IMPORTED_OLD_CWD_PACKAGE")')
    result = launch(root, tmp_path, 'books', AIFORSTUDY_PYTHON=sys.executable)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['argv'] == ['--workspace', str(root), 'books']


def test_source_launcher_relative_interpreter_override_is_package_relative(tmp_path):
    root = launcher_fixture(tmp_path)
    install_python(root / 'runtime/python')
    old_python = tmp_path / 'runtime/python'
    old_python.parent.mkdir()
    old_python.write_text('#!/bin/sh\nexit 73\n')
    old_python.chmod(0o755)
    result = launch(root, tmp_path, 'books', AIFORSTUDY_PYTHON='runtime/python')
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['argv'] == ['--workspace', str(root), 'books']


def test_source_launcher_does_not_inherit_another_python_prefix(tmp_path):
    import sysconfig
    root = launcher_fixture(tmp_path)
    (root / 'src/aiforstudy/__main__.py').write_text(
        'import json,os,sys;print(json.dumps({"prefix":sys.base_prefix,"pythonhome":os.environ.get("PYTHONHOME")}))')
    old_prefix = tmp_path / 'old-prefix'
    library = old_prefix / 'lib' / f'python{sys.version_info.major}.{sys.version_info.minor}'
    library.parent.mkdir(parents=True)
    library.symlink_to(sysconfig.get_path('stdlib'), target_is_directory=True)
    result = launch(root, tmp_path, 'books', AIFORSTUDY_PYTHON=sys.executable,
                    PYTHONHOME=str(old_prefix))
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)
    assert observed['pythonhome'] is None
    assert observed['prefix'] == sys.base_prefix


@pytest.mark.parametrize('option_position', ['before', 'after'])
def test_real_source_entry_allows_explicit_external_workspace(tmp_path, option_position):
    selected = make_workspace(tmp_path / 'external', 'External')
    old = make_workspace(tmp_path / 'old', 'Old')
    args = ['--workspace', str(selected), 'books', '--json'] if option_position == 'before' else [
        'books', '--json', '--workspace', str(selected)]
    result = launch(ROOT, old, *args, AIFORSTUDY_PYTHON=sys.executable,
                    AIFORSTUDY_WORKSPACE=str(old), PYTHONPATH=str(old))
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)
    assert observed['workspace'] == str(selected)
    assert observed['books'][0]['title'] == 'External'


@pytest.mark.parametrize('entry', ['module', 'installed_main'])
@pytest.mark.parametrize('selected_by', ['explicit_before', 'explicit_after', 'env', 'cwd'])
def test_module_and_installed_cli_workspace_priority(tmp_path, entry, selected_by):
    roots = {name: make_workspace(tmp_path / name, name) for name in ('explicit', 'env', 'cwd')}
    args = ['books', '--json']
    if selected_by == 'explicit_before':
        args = ['--workspace', str(roots['explicit']), *args]
    elif selected_by == 'explicit_after':
        args += ['--workspace', str(roots['explicit'])]
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
    env.pop('AIFORSTUDY_WORKSPACE', None)
    if selected_by != 'cwd':
        env['AIFORSTUDY_WORKSPACE'] = str(roots['env'])
    entry_args = ['-m', 'aiforstudy'] if entry == 'module' else [
        '-c', 'from aiforstudy.cli import main; raise SystemExit(main())']
    result = subprocess.run([sys.executable, *entry_args, *args], cwd=roots['cwd'],
                            env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    want = 'explicit' if selected_by.startswith('explicit') else selected_by
    observed = json.loads(result.stdout)
    assert observed['workspace'] == str(roots[want])
    assert observed['books'][0]['title'] == want


def test_ui_instances_keep_bound_workspace_after_cwd_and_environment_change(tmp_path, monkeypatch):
    from aiforstudy.ui.server import ControlServer
    roots = [make_workspace(tmp_path / name / 'workspace', name) for name in ('first', 'second')]
    servers = []
    for root in roots:
        monkeypatch.chdir(root.parent)
        servers.append(ControlServer(Workspace(Path('workspace'))))
    monkeypatch.setenv('AIFORSTUDY_WORKSPACE', str(roots[1]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        views = list(pool.map(lambda server: server.api_books(), servers))
    assert [view['books'][0]['title'] for view in views] == ['first', 'second']
    assert [view['workspace'] for view in views] == list(map(str, roots))
    assert Path.cwd() == roots[1].parent
    assert os.environ['AIFORSTUDY_WORKSPACE'] == str(roots[1])


def test_ui_implicit_workspace_is_selected_once(tmp_path, monkeypatch):
    from aiforstudy.ui.server import ControlServer
    first = make_workspace(tmp_path / 'first', 'First')
    second = make_workspace(tmp_path / 'second', 'Second')
    monkeypatch.setenv('AIFORSTUDY_WORKSPACE', str(first))
    server = ControlServer()
    monkeypatch.setenv('AIFORSTUDY_WORKSPACE', str(second))
    monkeypatch.chdir(second)
    assert server.api_books()['books'][0]['title'] == 'First'
    assert open_workspace().root == second


def test_ui_relative_asset_directory_is_bound_at_construction(tmp_path, monkeypatch):
    from aiforstudy.ui.server import ControlServer
    first = make_workspace(tmp_path / 'first', 'First')
    second = make_workspace(tmp_path / 'second', 'Second')
    for root, text in [(first, 'first-ui'), (second, 'second-ui')]:
        (root / 'ui').mkdir()
        (root / 'ui/index.html').write_text(text)
    monkeypatch.chdir(second)
    server = ControlServer(Workspace(first), ui_dir=Path('ui'))
    monkeypatch.chdir(tmp_path)
    assert server._static('index.html')[0] == b'first-ui'


@pytest.mark.parametrize('kind', ['artifact', 'diagnostic'])
def test_unicode_book_identity_can_open_its_registered_preview(tmp_path, kind):
    from aiforstudy.core.digest import digest_file
    from aiforstudy.ui.server import ControlServer
    workspace = make_workspace(tmp_path, 'Book')
    book_id = '新-教材'
    run = tmp_path / 'data/books' / book_id / 'runs/run-local'
    if kind == 'artifact':
        page = run / 'work/legacy/render/CH01/index.html'
    else:
        page = run / 'diagnostics/snapshot-local/index.html'
    page.parent.mkdir(parents=True)
    page.write_text('<!doctype html><p>Selected book</p>')
    state = {'book_id': book_id, 'status': 'succeeded', 'nodes': {}}
    if kind == 'artifact':
        state['nodes']['render'] = {'outputs': [{'kind': 'render.html',
            'path': str(page.relative_to(run)), 'content_digest': digest_file(page)}]}
    else:
        (page.parent / 'diagnostic-preview.json').write_text(json.dumps({
            'schema_version': 'DiagnosticPreviewV1', 'preview_only': True,
            'production_accepted': False,
            'resources': [{'path': 'index.html', 'sha256': digest_file(page)}],
        }))
    (run / 'state.json').write_text(json.dumps(state))
    server = ControlServer(Workspace(workspace))
    actual = server._artifact_file(book_id, 'run-local', 'CH01', 'index.html') if kind == 'artifact' else (
        server._diagnostic_file(book_id, 'run-local', 'snapshot-local', 'index.html'))
    assert actual == page
