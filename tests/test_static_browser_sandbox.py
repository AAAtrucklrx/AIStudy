"""Static SVG screenshot entry preserves Chromium sandbox and failure semantics."""
from pathlib import Path
import subprocess

import pytest

from aiforstudy.blocks.media.execution import rasterize_svg
from aiforstudy.errors import CapabilityError


@pytest.mark.parametrize('returncode',[0,1])
def test_svg_screenshot_uses_sandbox_and_rejects_missing_pixels(tmp_path,monkeypatch,returncode):
    svg=tmp_path/'input.svg';svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="500"/>')
    observed=[]
    monkeypatch.setattr('aiforstudy.checks.offline._browser_executable',lambda _:Path('/explicit/chromium'))
    def run(argv,**kwargs):
        observed.append(argv)
        return subprocess.CompletedProcess(argv,returncode,stdout=b'',stderr=b'offline sandbox refusal')
    monkeypatch.setattr('aiforstudy.blocks.media.execution.subprocess.run',run)
    with pytest.raises(CapabilityError,match='offline sandbox refusal'):
        rasterize_svg(svg,tmp_path/'output.png',workspace_root=tmp_path)
    assert len(observed)==1
    assert '--no-sandbox' not in observed[0]
    assert '--disable-setuid-sandbox' not in observed[0]
    assert observed[0][-1]==svg.as_uri()
    assert not (tmp_path/'output.png').exists()


def test_svg_missing_browser_is_capability_failure_before_subprocess(tmp_path,monkeypatch):
    monkeypatch.setattr('aiforstudy.checks.offline._browser_executable',lambda _:None)
    monkeypatch.setattr('aiforstudy.blocks.media.execution.subprocess.run',lambda *a,**k:pytest.fail('missing browser launched'))
    with pytest.raises(CapabilityError,match='Chromium'):
        rasterize_svg(tmp_path/'input.svg',tmp_path/'output.png',workspace_root=tmp_path)


def test_svg_timeout_does_not_publish_old_png_as_success(tmp_path,monkeypatch):
    from aiforstudy.blocks.media.execution import execute_static
    from aiforstudy.core.digest import digest_of
    from test_semantic_static_media import case,plot_spec
    content,approval,request=case(kind='plot',
        objects=[{'math_object_id':'f','kind':'scalar','expr':{'op':'var','name':'x'}}],
        symbols=[{'name':'x','domain':'real'}])
    class Client:
        def chat_json(self,*a,**k):return {'data':plot_spec()}
    old_png=tmp_path/('request-'+digest_of(request)[7:27]+'.screenshot.png')
    old_png.write_bytes(b'old image must not be published')
    profiles=[]
    monkeypatch.setattr('aiforstudy.checks.offline._browser_executable',lambda _:Path('/explicit/chromium'))
    def timeout(argv,**kwargs):
        assert old_png.exists()
        profiles.append(Path(next(arg.split('=',1)[1] for arg in argv if arg.startswith('--user-data-dir='))))
        raise subprocess.TimeoutExpired(argv,kwargs['timeout'])
    monkeypatch.setattr('aiforstudy.blocks.media.execution.subprocess.run',timeout)
    row=execute_static(request,content=content,approval=approval,out_dir=tmp_path,client=Client())
    assert row['state']=='failed' and 'TimeoutExpired' in row['reason']
    assert row['resources']==[] and 'display_evidence' not in row
    assert profiles and all(not profile.exists() for profile in profiles)
