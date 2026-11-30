"""Persisted Runner references cannot turn an existing original into a fallback."""
from copy import deepcopy
from pathlib import Path
import shutil

import pytest

from aiforstudy.contracts.artifact import ArtifactRef
from aiforstudy.core.digest import digest_file
from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.core.workspace import Workspace
from aiforstudy.errors import ContractError
from aiforstudy.pipeline.engine import build_engine
from aiforstudy.pipeline.runner import Runner
from aiforstudy.pipeline.services import Providers
from aiforstudy.pipeline.state import RunStore, NodeState, book_runs_root
from aiforstudy.contracts.enums import ExecutionState, QualityState
from support.runner_v5 import setup_book, _request


def copied_run(tmp_path):
    workspace = setup_book(tmp_path/'original')
    engine = build_engine(_request(), workspace, providers=Providers(is_stub=True), until='prepare')
    store = RunStore.create(book_runs_root(workspace.root, engine.request.book_id),
        engine.request, engine.plan, control=engine.services.control)
    output = store.work/'products/prepare/prepare.json'
    write_json_atomic(output, {'offline': 'original bytes'})
    ref = ArtifactRef(book_id=engine.request.book_id, kind='parse.catalog', logical_key='prepare',
        path=output, producer_stage='prepare').with_content()
    node = NodeState('prepare', 'prepare', 'book', execution_state=ExecutionState.SUCCEEDED,
        quality_state=QualityState.ACCEPTED, attempt=2, inputs_digest='frozen-input',
        outputs=[ref.as_dict()])
    store.update_node(node)
    copy = tmp_path/'copied'
    shutil.copytree(workspace.root, copy)
    copied_workspace = Workspace(copy)
    copied_engine = build_engine(_request(), copied_workspace, providers=Providers(is_stub=True), until='prepare')
    copied_store = RunStore(copy/store.root.relative_to(workspace.root), store.run_id)
    return engine, store, copied_engine, copied_store


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}


def forbid_original_reads(monkeypatch, original):
    real_open = Path.open
    def guarded(path, *args, **kwargs):
        if Path(path).resolve().is_relative_to(original.resolve()):
            pytest.fail('resume read the original copy: '+str(path))
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', guarded)


@pytest.mark.parametrize('field', ['outputs', 'input_files', 'input_digests', 'output_symlink',
    'input_symlink', 'input_directory_symlink', 'sibling_run_input', 'source_as_output'])
def test_copied_runner_refuses_foreign_history_before_bind_hash_or_write(tmp_path, monkeypatch, field):
    original_engine, original_store, engine, store = copied_run(tmp_path)
    state = read_json(store.state_path)
    node = state['nodes']['prepare']
    original_path = Path(node['outputs'][0]['path'])
    local_path = store.work/'products/prepare/prepare.json'
    if field != 'outputs':
        node['outputs'][0]['path'] = str(local_path)
    if field == 'input_files':
        node['input_files'] = [str(original_path)]
    elif field == 'input_digests':
        node['input_digests'] = {str(original_path): digest_file(original_path)}
    elif field == 'output_symlink':
        local_path.unlink()
        local_path.symlink_to(original_path)
    elif field in ('input_symlink', 'input_directory_symlink'):
        linked = engine.services.context.parse/'old-run.json'
        linked.symlink_to(original_path)
        node['input_files'] = [str(linked if field == 'input_symlink' else linked.parent)]
    elif field == 'sibling_run_input':
        sibling = store.root.parent/'other-run/work/prepare.json'
        write_json_atomic(sibling, {'offline': 'different run in same workspace'})
        node['input_files'] = [str(sibling)]
    elif field == 'source_as_output':
        node['outputs'][0]['path'] = str(engine.services.context.parse/'chapters.json')
    write_json_atomic(store.state_path, state)
    before_original = snapshot(original_engine.workspace.root)
    before_state = store.state_path.read_bytes()
    before_execution = (store.root/'execution.json').read_bytes()
    def forbidden_bind(*args, **kwargs):
        pytest.fail('restored path validation must precede execution journal binding')
    monkeypatch.setattr(engine.services.control, 'bind', forbidden_bind)
    with monkeypatch.context() as guard:
        forbid_original_reads(guard, original_engine.workspace.root)
        with pytest.raises(ContractError, match='恢复|运行|input|output|path'):
            Runner(engine.services, engine.graph, store, resume=True)
    assert snapshot(original_engine.workspace.root) == before_original
    assert store.state_path.read_bytes() == before_state
    assert (store.root/'execution.json').read_bytes() == before_execution


def test_run_store_cache_check_does_not_open_foreign_output(tmp_path, monkeypatch):
    engine_a, old_store, engine_b, store = copied_run(tmp_path)
    node = store.node_states()['prepare']
    with monkeypatch.context() as guard:
        forbid_original_reads(guard, engine_a.workspace.root)
        assert store.reusable(node, inputs_digest=node.inputs_digest) is False


@pytest.mark.parametrize('input_kind', ['parse', 'asset', 'pdf', 'runtime', 'relative_run'])
def test_current_external_inputs_and_local_outputs_remain_valid(tmp_path, input_kind):
    original_engine, old_store, engine, store = copied_run(tmp_path)
    config = read_json(engine.workspace.registry_path)
    entry = config['books'][engine.request.book_id]
    external = tmp_path/'explicit-source'
    if input_kind in ('parse', 'asset'):
        shutil.copytree(engine.services.context.parse, external)
        entry['parse'] = str(external)
        source = external/('chapters.json' if input_kind == 'parse' else 'images/current.png')
        if input_kind == 'asset':
            source.parent.mkdir(exist_ok=True)
            source.write_bytes(b'explicit current parse image')
    elif input_kind == 'pdf':
        external.mkdir()
        source = external/'book.pdf'
        source.write_bytes(b'explicit registered source')
        entry['sources'] = [{'kind': 'pdf', 'path': str(source), 'sha256': digest_file(source)}]
    elif input_kind == 'runtime':
        from aiforstudy.pipeline.stage_io import _repo_root
        source = _repo_root()/'blocks/parse/toc/cli.py'
    else:
        source = store.work/'products/prepare/prepare.json'
    write_json_atomic(engine.workspace.registry_path, config)
    engine = build_engine(_request(), engine.workspace, providers=Providers(is_stub=True), until='prepare')
    state = read_json(store.state_path)
    node = state['nodes']['prepare']
    node['outputs'][0]['path'] = str(store.work/'products/prepare/prepare.json')
    declared = 'products/prepare/prepare.json' if input_kind == 'relative_run' else str(source)
    node['input_files'] = [declared]
    node['input_digests'] = {declared: digest_file(source)}
    write_json_atomic(store.state_path, state)
    before = deepcopy(state['nodes'])
    runner = Runner(engine.services, engine.graph, store, resume=True)
    assert runner.store.node_states()['prepare'].attempt == 2
    assert read_json(store.state_path)['nodes'] == before
    assert store.reusable(store.node_states()['prepare'], inputs_digest='frozen-input')


def test_relative_input_cannot_escape_current_run_work(tmp_path, monkeypatch):
    original_engine, old_store, engine, store = copied_run(tmp_path)
    state = read_json(store.state_path)
    state['nodes']['prepare']['outputs'][0]['path'] = str(store.work/'products/prepare/prepare.json')
    state['nodes']['prepare']['input_files'] = ['../../../../../../original/ws/book/parse/chapters.json']
    write_json_atomic(store.state_path, state)
    with pytest.raises(ContractError, match='恢复|运行|input|path'):
        Runner(engine.services, engine.graph, store, resume=True)
