"""Native dependencies and workers must not import another workspace via cwd."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from aiforstudy.blocks.media import local_narration as narration
from aiforstudy.core.workspace import Workspace
from aiforstudy.providers.capabilities import _probe_python_env


@pytest.mark.parametrize('injection',['cwd','pythonpath'])
def test_native_capability_probe_ignores_foreign_python_modules(tmp_path,monkeypatch,injection):
    foreign=tmp_path/'foreign';foreign.mkdir()
    (foreign/'only_in_old_checkout.py').touch()
    dist=foreign/'only_in_old_checkout-9.9.dist-info';dist.mkdir()
    (dist/'METADATA').write_text('Metadata-Version: 2.1\nName: only-in-old-checkout\nVersion: 9.9\n')
    monkeypatch.delenv('AIFORSTUDY_MANIM_PYTHON',raising=False)
    monkeypatch.delenv('PYTHONPATH',raising=False)
    if injection=='cwd':monkeypatch.chdir(foreign)
    else:monkeypatch.setenv('PYTHONPATH',str(foreign))
    result=_probe_python_env('fixture',{'interpreter_candidates':[sys.executable],
        'modules':['only_in_old_checkout'],'distributions':['only-in-old-checkout']},Workspace(tmp_path))
    assert not result.available,result.detail


@pytest.mark.parametrize('injection',['cwd','pythonpath'])
def test_tts_runtime_identity_ignores_foreign_distribution_metadata(tmp_path,monkeypatch,injection):
    foreign=tmp_path/'foreign';foreign.mkdir()
    for name in ('mlx-audio','mlx','numpy','soundfile','transformers','tokenizers','safetensors'):
        dist=foreign/(name.replace('-','_')+'-0.6.5.dist-info');dist.mkdir()
        (dist/'METADATA').write_text('Metadata-Version: 2.1\nName: '+name+'\nVersion: 0.6.5\n')
    # This tiny virtualenv uses only standard library: no real model or GPU needed.
    venv=tmp_path/'native'
    subprocess.run([sys.executable,'-I','-m','venv','--without-pip',str(venv)],check=True)
    monkeypatch.delenv('PYTHONPATH',raising=False)
    if injection=='cwd':monkeypatch.chdir(foreign)
    else:monkeypatch.setenv('PYTHONPATH',str(foreign))
    with pytest.raises(subprocess.CalledProcessError):
        narration.runtime_identity(str(venv/'bin/python'))




def test_tts_worker_launch_ignores_foreign_cwd_package(tmp_path,monkeypatch):
    # Launch a real interpreter with fake project modules, never import a model.
    poison=tmp_path/'foreign';module=poison/'aiforstudy/blocks/media';module.mkdir(parents=True)
    for folder in (poison/'aiforstudy',poison/'aiforstudy/blocks',module):
        (folder/'__init__.py').touch()
    marker=tmp_path/'foreign-code-ran'
    (module/'local_speech_worker.py').write_text('from pathlib import Path\nPath('+repr(str(marker))+').touch()\n')
    manifest=tmp_path/'manifest.json';manifest.write_text(json.dumps({'status':'verified_complete','repo':'fixture','revision':'fixture','files':[]}))
    monkeypatch.setattr(narration,'runtime_identity',lambda _: {'python':'fixture','packages':{'mlx-audio':'0.6.5'}})
    backend=narration.AutoLocalQwenBackend({'model_dir':str(tmp_path),'model_manifest':str(manifest),
        'python':sys.executable,'cache_dir':str(tmp_path/'cache'),'lock_file':str(tmp_path/'gpu.lock')})
    observed=[]
    class WorkerStopped(Exception):pass
    def launch(argv,*,timeout,env,**kwargs):
        # A controlled target on PYTHONPATH proves precedence, without native imports.
        trusted=tmp_path/'trusted';target=trusted/'aiforstudy/blocks/media';target.mkdir(parents=True,exist_ok=True)
        for folder in (trusted/'aiforstudy',trusted/'aiforstudy/blocks',target):
            (folder/'__init__.py').touch()
        (target/'local_speech_worker.py').write_text('print("trusted-worker")\n')
        completed=subprocess.run(argv,env={**env,'PYTHONPATH':str(trusted)},capture_output=True,check=True)
        observed.append(completed.stdout)
        raise WorkerStopped()
    monkeypatch.setattr(narration,'run_worker',launch)
    monkeypatch.chdir(poison)
    with pytest.raises(WorkerStopped):
        backend.synthesize('离线测试',tmp_path/'out.wav')
    assert not marker.exists(),'worker imported another workspace through cwd'
    assert observed==[b'trusted-worker\n']

