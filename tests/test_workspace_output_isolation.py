"""Workspace/run ownership through the real registry, engine and resource reader."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import threading

import pytest

from aiforstudy.core import registry, resource_files
from aiforstudy.core.digest import digest_file
from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.core.workspace import Workspace
from aiforstudy.errors import ConfigError, ContractError


def empty_workspace(root):
    write_json_atomic(root/'config/books.json', {'workspace':'.','books':{}})
    return Workspace(root)


def media(run, value=b'local'):
    path = run/'work/media/U/R/final'
    path.mkdir(parents=True)
    (path/'figure.png').write_bytes(value)
    return path, {'relative_path':'figure.png', 'sha256':digest_file(path/'figure.png')}


def test_empty_registry_is_a_valid_first_run(tmp_path):
    ws = empty_workspace(tmp_path)
    assert registry.load_registry(ws).list_books() == []
    with pytest.raises(ConfigError, match='--book'):
        registry.load_registry(ws).require(None)


def test_registration_is_workspace_local_and_never_overwrites(tmp_path, monkeypatch):
    registered = []
    for label in ('A','B'):
        ws = empty_workspace(tmp_path/label)
        path = ws.root/'data/raw/教材.pdf'; path.parent.mkdir(parents=True)
        path.write_bytes(label.encode())
        monkeypatch.chdir(tmp_path)
        ctx = registry.register_book(ws, book_id='同名教材', title=label,
                                     source_path='data/raw/教材.pdf')
        assert ctx.sources[0].path == path
        assert ctx.sources[0].sha256 == digest_file(path)
        assert all(p.is_relative_to(ws.root) for p in (
            ctx.parse, ctx.lessons, ctx.audit, ctx.runs_root, ctx.releases_root, ctx.page_root()))
        before = ws.registry_path.read_bytes()
        with pytest.raises(ConfigError, match='已'):
            registry.register_book(ws, book_id='同名教材', title='changed', source_path=path)
        assert ws.registry_path.read_bytes() == before
        registered.append(ctx)
    assert registered[0].sources[0].sha256 != registered[1].sources[0].sha256


@pytest.mark.parametrize('book_id', ['../elsewhere','bad/name','bad\\name','.hidden','bad name'])
def test_registration_rejects_path_like_ids(tmp_path, book_id):
    ws = empty_workspace(tmp_path)
    source = ws.root/'source.pdf'; source.write_bytes(b'pdf')
    with pytest.raises(ConfigError, match='book_id'):
        registry.register_book(ws, book_id=book_id, title='book', source_path=source)
    assert registry.load_registry(ws).list_books() == []


def test_existing_original_is_never_used_by_copied_run(tmp_path):
    original, receipt = media(tmp_path/'original')
    current, _ = media(tmp_path/'copy')
    found = resource_files.relocated_source_dir(original,[receipt],run_root=tmp_path/'copy')
    assert found == current
    assert resource_files.verified_resource_file(found,receipt).read_bytes() == b'local'
    (current/'figure.png').unlink()
    found = resource_files.relocated_source_dir(original,[receipt],run_root=tmp_path/'copy')
    assert found == current, 'missing local files must not redirect to existing original bytes'
    with pytest.raises(ContractError, match='missing'):
        resource_files.verified_resource_file(found,receipt)


def test_tampered_local_copy_does_not_fall_back_to_valid_original(tmp_path):
    original, receipt = media(tmp_path/'original')
    current, _ = media(tmp_path/'copy',b'tampered')
    found = resource_files.relocated_source_dir(original,[receipt],run_root=tmp_path/'copy')
    assert found == current
    with pytest.raises(ContractError, match='hash'):
        resource_files.verified_resource_file(found,receipt)


@pytest.mark.parametrize('source', ['../foreign','/somewhere/foreign'])
def test_run_bound_resource_directory_cannot_escape(tmp_path, source):
    with pytest.raises(ContractError):
        resource_files.relocated_source_dir(source,run_root=tmp_path/'run')


def test_runner_binds_resource_context_during_execution_and_resets_it(tmp_path, monkeypatch):
    from aiforstudy.pipeline.engine import build_engine
    from aiforstudy.pipeline.runner import Runner
    from aiforstudy.pipeline.state import RunStore, book_runs_root
    from aiforstudy.pipeline.services import Providers
    from support.runner_v5 import setup_book, _request
    runners = []
    for label in ('A','B'):
        ws = setup_book(tmp_path/label)
        engine = build_engine(_request(),ws,providers=Providers(is_stub=True),until='body')
        store = RunStore.create(book_runs_root(ws.root,engine.request.book_id),engine.request,engine.plan,
                                control=engine.services.control)
        runners.append(Runner(engine.services,engine.graph,store))
    barrier = threading.Barrier(2)
    def run_bound(self):
        barrier.wait(timeout=10)
        return resource_files.relocated_source_dir('work/media/U')
    monkeypatch.setattr(Runner,'_run_bound',run_bound)
    resource_files.set_current_run_root(None)
    def invoke(runner):
        result = runner.run()
        assert resource_files.relocated_source_dir('work/media/U') == Path('work/media/U')
        return result
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(invoke,runners))
    assert results == [r.store.work/'media/U' for r in runners]


def test_engine_refuses_a_foreign_queued_store_before_writing(tmp_path):
    from aiforstudy.pipeline.engine import build_engine, execute
    from aiforstudy.pipeline.state import RunStore, book_runs_root
    from aiforstudy.pipeline.services import Providers
    from support.runner_v5 import setup_book, _request
    a,b = [build_engine(_request(),setup_book(tmp_path/label),providers=Providers(is_stub=True),until='body')
           for label in ('A','B')]
    store = RunStore.create(book_runs_root(a.workspace.root,a.request.book_id),a.request,a.plan,
                            control=a.services.control)
    before = store.state_path.read_bytes()
    with pytest.raises(ContractError, match='工作区|workspace'):
        execute(b,store=store)
    assert store.state_path.read_bytes() == before
    assert not (book_runs_root(b.workspace.root,b.request.book_id).parent/'.run.lock').exists()


def test_engine_refuses_implicit_symlink_to_other_workspace_run_root(tmp_path):
    from aiforstudy.pipeline.engine import build_engine, execute
    from aiforstudy.pipeline.state import book_runs_root
    from aiforstudy.pipeline.services import Providers
    from support.runner_v5 import setup_book, _request
    workspace = setup_book(tmp_path/'B')
    foreign = tmp_path/'A/runs'; foreign.mkdir(parents=True)
    root = book_runs_root(workspace.root,_request().book_id)
    root.parent.mkdir(parents=True); root.symlink_to(foreign, target_is_directory=True)
    with pytest.raises(ContractError,match='工作区|workspace'):
        engine = build_engine(_request(),workspace,providers=Providers(is_stub=True),until='body')
        execute(engine)
    assert list(foreign.iterdir()) == []
    assert not (root.parent/'.run.lock').exists()


def test_legacy_pdf_pointer_is_not_resolved_against_source_checkout(tmp_path, monkeypatch):
    from aiforstudy.pipeline.preparation import _directory_source
    from aiforstudy.pipeline.stage_io import _legacy
    ws = empty_workspace(tmp_path/'target')
    parse = ws.root/'parse'; parse.mkdir()
    (parse/'pdf.path').write_text('data/raw/same.pdf')
    foreign = tmp_path/'foreign'; (foreign/'data/raw').mkdir(parents=True)
    (foreign/'data/raw/same.pdf').write_bytes(b'old-book')
    monkeypatch.setattr(_legacy('blocks.parse.toc.cli'),'ROOT',foreign)
    from types import SimpleNamespace
    ctx = SimpleNamespace(workspace=ws.root,parse=parse,sources=())
    pdf, problem = _directory_source(ctx)
    assert pdf is None and problem
    local = ws.root/'data/raw/same.pdf'; local.parent.mkdir(parents=True); local.write_bytes(b'new-book')
    assert _directory_source(ctx) == (local,None)


def test_legacy_slug_cannot_guess_a_pdf_in_another_checkout(tmp_path, monkeypatch):
    from aiforstudy.pipeline.preparation import _directory_source
    from aiforstudy.pipeline.stage_io import _legacy
    from types import SimpleNamespace
    ws = empty_workspace(tmp_path/'target')
    parse = ws.root/'complex-analysis-v2'; parse.mkdir()
    foreign = tmp_path/'foreign'; (foreign/'data/raw').mkdir(parents=True)
    (foreign/'data/raw/复变函数.pdf').write_bytes(b'old-book')
    monkeypatch.setattr(_legacy('blocks.parse.toc.cli'),'ROOT',foreign)
    pdf, problem = _directory_source(SimpleNamespace(workspace=ws.root,parse=parse,sources=()))
    assert pdf is None and problem


def test_parallel_same_ids_keep_stage_files_and_reader_in_workspace(tmp_path, monkeypatch):
    """Real release stages/Runner/files; replace only model, renderer and browser I/O."""
    from PIL import Image
    from aiforstudy.blocks.media import code_runtime, validation
    from aiforstudy.checks import offline
    from aiforstudy.core.review_mode import current_review_mode
    from aiforstudy.pipeline import media as media_pipeline
    from aiforstudy.pipeline.engine import build_engine, execute
    from aiforstudy.pipeline.services import Providers
    from integration.test_balanced_end_to_end import BalancedTransport
    from support.runner_v5 import setup_book, _request, UNIT
    engines = []
    for label,mode in [('A','balanced'),('B','json_only')]:
        ws = setup_book(tmp_path/label)
        write_json_atomic(ws.config/'review_mode.json',{'mode':mode})
        transport = BalancedTransport(False)
        original_body = transport.body
        transport.body = lambda rev, f=original_body, label=label: f(rev)+' 工作区标记：'+label
        engines.append(build_engine(_request(),ws,providers=Providers(llm=transport)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(code_runtime,'preflight_generated_code',lambda *a,**k:{'ok':True})
    monkeypatch.setattr(media_pipeline,'_animation_runtime_identity',lambda *a:{'environment':'offline'})
    barrier = threading.Barrier(2)
    def render(program, *, out_dir, **kwargs):
        barrier.wait(timeout=30)
        out_dir = Path(out_dir); out_dir.mkdir(parents=True,exist_ok=True)
        active = resource_files.relocated_source_dir('work')
        assert out_dir.is_relative_to(active)
        label = 'A' if out_dir.is_relative_to(engines[0].workspace.root) else 'B'
        assert current_review_mode() == ('balanced' if label=='A' else 'json_only')
        path = out_dir/'figure.png'
        Image.new('RGB',(640,360),'red' if label=='A' else 'blue').save(path)
        return {'status':'ok','source_dir':str(out_dir),'resources':[
            {'kind':'image','relative_path':path.name,'sha256':digest_file(path)}],
            'steps':[],'compiler_hash':'offline','environment_hash':'offline','technical_report':{}}
    def capture(path, *, out_dir, **kwargs):
        target = Path(out_dir)/'display.png'; target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(Path(path).read_bytes())
        return [{'image_path':str(target),'image_hash':digest_file(target),'profile_id':'desktop'}]
    monkeypatch.setattr(code_runtime,'render_generated_code',render)
    monkeypatch.setattr(validation,'capture_display',capture)
    monkeypatch.setattr(offline,'check_browser_execution',lambda *a,**k:
        offline.OfflineCheck('browser-execution','blocked','offline isolation boundary'))
    with ThreadPoolExecutor(2) as pool:
        finished = list(pool.map(execute,engines))
    hashes = []
    for label,engine,(result,store) in zip(('A','B'),engines,finished):
        assert not result.failed_nodes and not result.blocked_nodes,result.as_dict()
        assert store.root.is_relative_to(engine.workspace.root)
        assert read_json(store.root/'state.json')['review_mode'] == ('balanced' if label=='A' else 'json_only')
        manifest = read_json(store.work/'products/figures'/f'{UNIT}.json')['payload']['requests'][0]
        review_calls = engine.services.providers.llm.roles.count('media_substantive_review')
        if label == 'A':
            assert review_calls == 1
            assert manifest['review_outcome']['status'] == 'verified'
        else:
            assert review_calls == 0
            assert manifest['review_outcome']['status'] == 'unverified'
            assert manifest['review_status'] == 'not_run'
        assert Path(manifest['source_dir']).is_relative_to(store.work)
        resource = manifest['resources'][0]
        assert resource_files.verified_resource_file(manifest['source_dir'],resource).is_file()
        hashes.append(resource['sha256'])
        chapter = next((store.work/'legacy/render').glob('*/index.html')).parent
        reader = (chapter/'data/data.js').read_text()
        assert '工作区标记：'+label in reader
        assert '工作区标记：'+('B' if label=='A' else 'A') not in reader
        assert result.preview_available and not result.release_ready
        assert (store.root/'execution.json').is_file() and (store.root/'events.jsonl').is_file()
    assert hashes[0] != hashes[1]
