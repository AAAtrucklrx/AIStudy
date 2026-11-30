"""Optional runtime configuration follows the selected workspace, not cwd."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_workspace_runtime_isolation import pair
from aiforstudy.blocks.visual import manim_adapter, worker
from aiforstudy.core.video_analysis import VideoAnalysisService
from aiforstudy.providers import capabilities


@pytest.mark.parametrize('custom_value',['custom-scratch',None])
def test_sandbox_probe_and_renderer_share_configured_scratch_environment(pair,monkeypatch,custom_value):
    selected,old=pair
    path=selected.config/'capabilities.json';config=json.loads(path.read_text())
    config['render_environment']['scratch_env']='AIFS_TEST_SELECTED_SCRATCH'
    path.write_text(json.dumps(config))
    legacy=old.root/'legacy-probe-output'
    monkeypatch.setenv('AIFORSTUDY_MANIM_SCRATCH',str(legacy))
    monkeypatch.setenv('AIFORSTUDY_FFMPEG',str(selected.root/'bin/ffmpeg'))
    if custom_value:monkeypatch.setenv('AIFS_TEST_SELECTED_SCRATCH',custom_value)
    else:monkeypatch.delenv('AIFS_TEST_SELECTED_SCRATCH',raising=False)
    observed=[]
    def probe(*,services,**kwargs):
        observed.append(services.scratch_root)
        services.scratch_root.mkdir(parents=True)
        (services.scratch_root/'offline-probe-evidence').touch()
        return {'isolation':{'safe':True},'probe_paths':[]}
    monkeypatch.setattr(worker,'select_isolation',lambda _:SimpleNamespace(available=True,backend='offline-fixture'))
    monkeypatch.setattr(worker,'probe_isolation',probe)
    result=capabilities._probe_sandbox('fixture',config['render_environment'],selected)
    service=manim_adapter.default_services(workspace_root=selected.root)
    assert result.available
    assert observed==[service.scratch_root/'probe']
    assert service.scratch_root==selected.root/(custom_value or '.cache/manim')
    assert (observed[0]/'offline-probe-evidence').is_file()
    assert not legacy.exists()


FIELDS=('asr_python','asr_model','ocr_python','sample')


def video_paths(root,base):
    values={'asr_python':base+'/asr-python','asr_model':base+'/model',
            'ocr_python':base+'/ocr-python','sample':base+'/sample.mp4'}
    for field,value in values.items():
        path=root/value
        if field=='asr_model':
            path.mkdir(parents=True,exist_ok=True);(path/'model.safetensors').write_bytes(root.name.encode())
        else:
            path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((root.name+':'+value).encode())
    return values


@pytest.mark.parametrize('selection',['config','env','absolute','disabled','absent'])
def test_optional_video_paths_and_consumers_are_workspace_bound(pair,monkeypatch,selection):
    selected,old=pair
    for field in FIELDS:monkeypatch.delenv('AIFORSTUDY_VIDEO_'+field.upper(),raising=False)
    configured=video_paths(selected.root,'configured')
    video_paths(old.root,'configured')
    chosen=video_paths(selected.root,'override')
    video_paths(old.root,'override')
    if selection=='env':
        for field,value in chosen.items():monkeypatch.setenv('AIFORSTUDY_VIDEO_'+field.upper(),value)
    elif selection=='absolute':
        configured={field:str(old.root/value) for field,value in configured.items()}
        chosen=configured
    elif selection in ('disabled','absent'):
        chosen={field:'' for field in FIELDS}
        if selection=='disabled':
            for field in FIELDS:monkeypatch.setenv('AIFORSTUDY_VIDEO_'+field.upper(),'')
    else:chosen=configured
    if selection!='absent':
        (selected.config/'video-analysis.json').write_text(json.dumps({**configured,'sample_url':'https://example.invalid/source'}))
    service=VideoAnalysisService(selected.root)
    if selection in ('disabled','absent'):
        assert all(service.config[field]=='' for field in FIELDS)
        with pytest.raises(ValueError,match='No video sample'):service.sample()
        return
    expected={field:str(Path(value) if Path(value).is_absolute() else selected.root/value) for field,value in chosen.items()}
    assert {field:service.config[field] for field in FIELDS}==expected
    assert service.config['sample_url']=='https://example.invalid/source'
    sample=service.sample()
    assert (service.uploads/(sample['id']+'.video')).read_bytes()==Path(expected['sample']).read_bytes()
    calls=[]
    def native_metadata(argv,**kwargs):
        calls.append(argv[0]);return SimpleNamespace(returncode=0,stdout='{}')
    monkeypatch.setattr('aiforstudy.core.video_analysis.subprocess.run',native_metadata)
    identity=service._dependency_identity()
    assert calls==[expected['asr_python'],expected['ocr_python']]
    assert identity['asr_model']['path']==expected['asr_model']


def test_missing_local_video_dependencies_do_not_borrow_same_named_old_workspace(pair,monkeypatch):
    selected,old=pair
    for field in FIELDS:monkeypatch.delenv('AIFORSTUDY_VIDEO_'+field.upper(),raising=False)
    configured=video_paths(old.root,'configured')
    (selected.config/'video-analysis.json').write_text(json.dumps(configured))
    service=VideoAnalysisService(selected.root)
    report=service.capabilities()
    assert not report['sample_available']
    assert not any(report['dependencies'][field] for field in ('asr_python','asr_model','ocr_python'))
    with pytest.raises(FileNotFoundError):service.sample()
