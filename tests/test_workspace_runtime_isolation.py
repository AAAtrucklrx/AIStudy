"""Runtime paths follow the selected workspace, independent of process cwd."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiforstudy.core.workspace import Workspace
from aiforstudy.errors import ConfigError
from aiforstudy.providers import capabilities as caps
from aiforstudy.blocks.visual import worker, manim_adapter
from aiforstudy.blocks.media import local_narration, narration, dependencies, validation
from aiforstudy.checks import offline


def make_workspace(root):
    (root/'config').mkdir(parents=True)
    (root/'config/books.json').write_text('{}')
    for name in ('bin/python', 'bin/ffmpeg', 'bin/node', 'bin/chrome', 'fonts/cjk.otf', 'runtime/worker/run_scene.py'):
        path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('');path.chmod(0o755)
    (root/'node_modules/playwright').mkdir(parents=True)
    cfg={'render_environment':{'worker_dir':'runtime/worker','interpreter_candidates':['bin/python']},
         'fonts':{'noto-cjk-sc':{'family':'Noto Sans CJK SC','paths':['fonts/cjk.otf']}},
         'binaries':{'ffmpeg':{'fallback_paths':['bin/ffmpeg']}},
         'browser_acceptance':{'playwright_module':'node_modules/playwright'}}
    (root/'config/capabilities.json').write_text(json.dumps(cfg))
    (root/'manifest.json').write_text(json.dumps({'status':'verified_complete','repo':'fixture','revision':root.name,'files':[]}))
    return Workspace(root)


@pytest.fixture(params=("a", "b", "outside"))
def pair(tmp_path, monkeypatch, request):
    for name in ('AIFORSTUDY_MANIM_PYTHON','AIFORSTUDY_MANIM_WORKER','AIFORSTUDY_MANIM_SCRATCH','AIFS_BROWSER_EXECUTABLE','AIFS_BROWSER_NODE','AIFS_PLAYWRIGHT_MODULE'):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setattr(local_narration,'runtime_identity',lambda python:{'python':'fixture','packages':{'mlx-audio':'0.6.5'}})
    a,b=make_workspace(tmp_path/'a'),make_workspace(tmp_path/'b')
    (tmp_path/"outside").mkdir()
    monkeypatch.chdir(tmp_path/request.param)
    return a,b


def test_relative_interpreter_and_font_ignore_foreign_cwd(pair):
    a,b=pair
    assert caps.resolve_manim_interpreter(a.root)==str(a.root/'bin/python')
    font=caps.probe(a).by_name()['font:noto-cjk-sc']
    assert font.probe[1]==str(a.root/'fonts/cjk.otf')
    assert caps.binary_fallback_paths(a,'ffmpeg')==[str(a.root/'bin/ffmpeg')]


def test_relative_interpreter_override_is_authoritative(pair,monkeypatch):
    a,b=pair
    monkeypatch.setenv('AIFORSTUDY_MANIM_PYTHON','bin/python')
    assert caps.resolve_manim_interpreter(a.root)==str(a.root/'bin/python')
    monkeypatch.setenv('AIFORSTUDY_MANIM_PYTHON','missing-python')
    assert caps.resolve_manim_interpreter(a.root)==''


def test_worker_relative_override_and_missing_override_do_not_fallback(pair,monkeypatch):
    a,b=pair
    assert worker.resolve_worker_dir('runtime/worker',a.root)==a.root/'runtime/worker'
    monkeypatch.setenv('AIFORSTUDY_MANIM_WORKER',str(b.root/'runtime/worker'))
    assert worker.resolve_worker_dir('runtime/worker',a.root)==a.root/'runtime/worker'
    with pytest.raises(ConfigError):worker.resolve_worker_dir('missing-worker',a.root)
    monkeypatch.setenv('AIFORSTUDY_MANIM_WORKER','missing-worker')
    with pytest.raises(ConfigError):worker.resolve_worker_dir(workspace_root=a.root)


def test_services_use_config_worker_and_workspace_writable_paths(pair,monkeypatch):
    a,b=pair
    monkeypatch.setenv('AIFORSTUDY_FFMPEG',str(a.root/'bin/ffmpeg'))
    first=manim_adapter.default_services(workspace_root=a.root,cache_dir='cache',scratch_root='scratch')
    second=manim_adapter.default_services(workspace_root=b.root)
    assert first.worker_dir==a.root/'runtime/worker'
    assert first.scratch_root==a.root/'scratch' and first.cache_dir==a.root/'cache'
    assert second.scratch_root.is_relative_to(b.root)
    assert first.font=={'family':'Noto Sans CJK SC','file':str(a.root/'fonts/cjk.otf')}
    assert first.worker_services().font==first.font


def test_browser_override_relative_and_missing_is_authoritative(pair,monkeypatch):
    a,b=pair
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE','bin/chrome')
    assert offline._browser_executable(a.root)==a.root/'bin/chrome'
    monkeypatch.setenv('AIFS_BROWSER_NODE','bin/node')
    assert validation.display_runtime(a.root)==(a.root/'bin/chrome',a.root/'bin/node',a.root/'node_modules/playwright')
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE','missing-chrome')
    assert offline._browser_executable(a.root) is None


def test_browser_does_not_borrow_package_checkout(pair,monkeypatch):
    a,b=pair
    browser=b.root/'.devtools/chrome/chrome-linux64/chrome';browser.parent.mkdir(parents=True);browser.touch();browser.chmod(0o755)
    monkeypatch.setattr(offline,'__file__',str(b.root/'src/aiforstudy/checks/offline.py'))
    monkeypatch.setattr(offline.shutil,'which',lambda name:None)
    assert offline._browser_executable(a.root) is None


def test_tts_config_and_env_paths_are_workspace_relative_keep_global_gpu_lock(pair,monkeypatch):
    a,b=pair
    config={'backend':'local-qwen','model_dir':'.','model_manifest':'manifest.json','python':'bin/python','cache_dir':'cache/pcm'}
    first=narration.configured_backend(config,workspace_root=a.root)
    second=narration.configured_backend(config,workspace_root=b.root)
    assert first.paths['model_manifest']==str(a.root/'manifest.json')
    assert first.paths['python']==str(a.root/'bin/python')
    assert first.cache==a.root/'cache/pcm' and second.cache==b.root/'cache/pcm'
    assert first.lock==second.lock
    for name,value in [('MODEL_DIR','.'),('MODEL_MANIFEST','manifest.json'),('PYTHON','bin/python'),('CACHE_DIR','cache/pcm')]:
        monkeypatch.setenv('AIFORSTUDY_TTS_'+name,value)
    env=narration.configured_backend({'backend':'local-qwen'},workspace_root=a.root)
    assert env.paths==first.paths
    cached=narration.configured_backend({'backend':'local-cache','cache_dir':'cache/pcm','identity':{'revision':'a'}},workspace_root=a.root)
    assert cached.cache==first.cache


def test_asset_module_cache_refreshes_content_and_keeps_workspaces_separate(pair):
    a,b=pair
    for root,value in ((a.root,1),(b.root,3)):(root/'runtime/worker/policy.py').write_text('VALUE = '+str(value)+'\n')
    first=worker.load_asset(a.root/'runtime/worker','policy')
    other=worker.load_asset(b.root/'runtime/worker','policy')
    path=a.root/'runtime/worker/policy.py';stamp=path.stat();path.write_text('VALUE = 2\n');os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    assert first.VALUE==1 and other.VALUE==3
    assert worker.load_asset(a.root/'runtime/worker','policy').VALUE==2


def test_file_digest_cache_cannot_reuse_same_size_same_mtime_content(pair):
    a,_=pair
    path=a.root/'manifest.json';before=dependencies.file_identity(path);stamp=path.stat()
    path.write_text(path.read_text().replace('fixture','changed'));os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    assert dependencies.file_identity(path)!=before


def test_services_argument_env_config_default_precedence(pair,monkeypatch):
    a,b=pair
    monkeypatch.setenv('AIFORSTUDY_FFMPEG',str(a.root/'bin/ffmpeg'))
    monkeypatch.setenv('AIFORSTUDY_MANIM_WORKER',str(b.root/'runtime/worker'))
    monkeypatch.setenv('AIFORSTUDY_MANIM_SCRATCH','env-scratch')
    env=manim_adapter.default_services(workspace_root=a.root)
    explicit=manim_adapter.default_services(workspace_root=a.root,worker_dir='runtime/worker',scratch_root='explicit-scratch')
    assert env.worker_dir==b.root/'runtime/worker'
    assert env.scratch_root==a.root/'env-scratch'
    assert explicit.worker_dir==a.root/'runtime/worker'
    assert explicit.scratch_root==a.root/'explicit-scratch'
    assert worker.resolve_worker_dir(workspace_root=a.root)==b.root/'runtime/worker'
    monkeypatch.delenv('AIFORSTUDY_MANIM_WORKER')
    assert worker.resolve_worker_dir(workspace_root=a.root)==a.root/'runtime/worker'


def test_tts_explicit_config_precedes_env_and_missing_model_blocks_cache(pair,monkeypatch):
    a,b=pair
    monkeypatch.setenv('AIFORSTUDY_TTS_MODEL_MANIFEST',str(b.root/'manifest.json'))
    config={'backend':'local-qwen','model_dir':'.','model_manifest':'manifest.json','python':'bin/python','cache_dir':'cache/pcm'}
    selected=narration.configured_backend(config,workspace_root=a.root)
    assert selected.paths['model_manifest']==str(a.root/'manifest.json')
    manifest=json.loads((a.root/'manifest.json').read_text())
    manifest['files']=[{'file':'missing.safetensors','sha256':'a'*64}]
    (a.root/'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(local_narration,'runtime_identity',lambda *a:pytest.fail('model verification must fail before runtime/cache reuse'))
    with pytest.raises(ValueError,match='model file differs'):
        local_narration.narration_dependency_identity(config,workspace_root=a.root)


def test_selected_font_is_read_only_and_worker_caches_are_scratch_owned(pair):
    a,b=pair
    assets=Path(__file__).resolve().parents[1]/'tools/manim_worker'
    policy=worker.load_asset(assets,'policy')
    scratch=a.root/'scratch';scratch.mkdir()
    font=str(a.root/'fonts/cjk.otf')
    paths=policy.sandbox_paths(interpreter=str(a.root/'bin/python'),worker_dir=str(assets),
                               scratch=str(scratch),output=str(a.root/'out'),extra_read_only=(font,))
    assert font in paths['read_only'] and font not in paths['read_write']
    env=policy.worker_env(interpreter=str(a.root/'bin/python'),worker_dir=str(assets),scratch=str(scratch),
                          host_env={'AIFORSTUDY_MANIM_FONT_FILE':font,'AIFORSTUDY_MANIM_FONT_FAMILY':'Noto Sans CJK SC'})
    assert env['AIFORSTUDY_MANIM_FONT_FILE']==font
    for name in ('HOME','TMPDIR','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_CONFIG_HOME','TEXMFVAR','TEXMFCACHE','MPLCONFIGDIR'):
        assert Path(env[name]).is_relative_to(scratch)


def test_shipped_manim_interpreter_defaults_are_workspace_owned():
    config=json.loads((Path(__file__).resolve().parents[1]/'config/capabilities.json').read_text())
    candidates=config['render_environment']['interpreter_candidates']
    defaults=[value for value in candidates if not value.startswith('{env:')]
    assert defaults and all(value.startswith('{workspace}/') for value in defaults)


def test_tts_worker_implementation_changes_shared_cache_identity(tmp_path,monkeypatch):
    entry=tmp_path/'local_narration.py';entry.write_text('adapter one')
    speech=tmp_path/'local_speech_worker.py';speech.write_text('worker one')
    monkeypatch.setattr(local_narration,'__file__',str(entry))
    manifest={'repo':'fixture','revision':'a','status':'verified_complete','files':[]}
    before=local_narration.cache_key('同一句话',local_narration.worker_identity(manifest))
    speech.write_text('worker two')
    assert local_narration.cache_key('同一句话',local_narration.worker_identity(manifest))!=before


def test_tts_cache_hit_rejects_changed_model_bytes(pair):
    import hashlib
    import wave
    a,b=pair
    model=a.root/'weights.bin';model.write_bytes(b'verified')
    manifest=json.loads((a.root/'manifest.json').read_text())
    manifest['files']=[{'file':'weights.bin','sha256':hashlib.sha256(model.read_bytes()).hexdigest()}]
    (a.root/'manifest.json').write_text(json.dumps(manifest))
    backend=narration.configured_backend({'backend':'local-qwen','model_dir':'.','model_manifest':'manifest.json','python':'bin/python','cache_dir':str(b.root/'shared-cache')},workspace_root=a.root)
    text='同一句话';key=local_narration.cache_key(text,backend.source);folder=backend.cache/key;folder.mkdir(parents=True)
    with wave.open(str(folder/'audio.wav'),'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(24000);stream.writeframes(b'\x01\x00'*24000)
    (folder/'result.json').write_text(json.dumps({'cache_key':key,'identity':backend.source,'text':text,'audio_sha256':local_narration.digest(folder/'audio.wav')}))
    model.write_bytes(b'changed!')
    with pytest.raises(ValueError,match='model file differs'):
        backend.synthesize(text,a.root/'out.wav')
    assert not (a.root/'out.wav').exists()


@pytest.mark.parametrize('explicit',(False,True))
def test_manim_installer_resolves_target_without_installing(tmp_path,explicit):
    import subprocess
    repo=Path(__file__).resolve().parents[1]
    scripts=tmp_path/'bin';scripts.mkdir()
    for tool in ('pkg-config','cc','ffmpeg','ffprobe','latex','dvisvgm'):
        path=scripts/tool;path.write_text('#!/bin/sh\nexit 0\n');path.chmod(0o755)
    python=scripts/'probe-python'
    python.write_text('#!/bin/sh\nif [ "$1" = "-m" ] && [ "$2" = "venv" ]; then printf "%s\\n" "$4"; exit 97; fi\nexit 0\n')
    python.chmod(0o755)
    env={**os.environ,'PATH':str(scripts)+':/usr/bin:/bin','AIFORSTUDY_BOOTSTRAP_PYTHON':str(python)}
    args=['bash','-x',str(repo/'tools/manim_worker/install_manim_env.sh')]
    target=tmp_path/'explicit-environment' if explicit else repo/'.venv-manim-linux'
    if explicit:args.append(str(target))
    if explicit:env['AIFORSTUDY_BOOTSTRAP_PIP']=str(tmp_path/'explicit-bootstrap')
    else:env.pop('AIFORSTUDY_BOOTSTRAP_PIP',None)
    result=subprocess.run(args,cwd=tmp_path,env=env,text=True,capture_output=True)
    assert result.returncode==97, result.stderr
    assert result.stdout.strip()==str(target)
    bootstrap=tmp_path/'explicit-bootstrap' if explicit else repo/'.venv-linux/bin/python'
    assert str(bootstrap) in result.stderr
    assert not (tmp_path/'explicit-environment').exists()


def test_shared_tts_cache_tracks_selected_interpreter_and_native_runtime(pair,monkeypatch):
    a,b=pair
    manifest=json.loads((a.root/'manifest.json').read_text())
    (b.root/'manifest.json').write_text(json.dumps(manifest))
    def metadata(python):return {'python':'3.12','packages':{'mlx-audio':'0.6.5','numpy':Path(python).parent.parent.name}}
    monkeypatch.setattr(local_narration,'runtime_identity',metadata)
    config={'backend':'local-qwen','model_dir':'.','model_manifest':'manifest.json','python':'bin/python','cache_dir':str(a.root/'shared-pcm')}
    first=narration.configured_backend(config,workspace_root=a.root)
    other=narration.configured_backend(config,workspace_root=b.root)
    assert first.cache==other.cache
    assert local_narration.cache_key('同一句话',first.source)!=local_narration.cache_key('同一句话',other.source)
    monkeypatch.setattr(local_narration,'runtime_identity',lambda python:{'python':'3.12','packages':{'mlx-audio':'0.6.5','numpy':'changed'}})
    changed=narration.configured_backend(config,workspace_root=a.root)
    assert local_narration.cache_key('同一句话',changed.source)!=local_narration.cache_key('同一句话',first.source)
