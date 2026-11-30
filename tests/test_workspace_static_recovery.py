"""A copied run must recover legacy static media without touching its old run."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest
from PIL import Image

from aiforstudy.blocks.media import execution
from aiforstudy.blocks.media.math_context import ApprovedMathContext
from aiforstudy.core.digest import digest_file, digest_of
from aiforstudy.core.resource_files import resource_run_root
from aiforstudy.pipeline.diagnostics import technical_ticket
from test_semantic_static_media import case, plot_spec, const


def fixture(tmp_path, kind):
    content, approval, request = case(kind='plot',
        objects=[{'math_object_id':'f','kind':'scalar','expr':{'op':'var','name':'x'}}],
        symbols=[{'name':'x','domain':'real'}])
    request['kind']=kind
    if kind=='source_image':
        request.update(source_image_id='IMG',math_model_refs=[],object_refs=[],claim_ids=[])
        for criterion in request['acceptance_criteria']:
            criterion.update(kind='source',evidence_required=['source_provenance','rendered_frame'])
        request['criteria_digest']=digest_of(request['acceptance_criteria'])
    context=ApprovedMathContext.from_content_binding(content,approval,request)
    old_run=tmp_path/'old-run';new_run=tmp_path/'copy-run'
    old=old_run/'work/media/U/R';old.mkdir(parents=True)
    image=old/'figure.png';Image.new('RGB',(8,8),'orange').save(image)
    resources=[{'relative_path':image.name,'kind':'image','sha256':digest_file(image)}]
    spec=plot_spec();spec['layout']={'font_size':24,'label_offsets':{}}
    if kind=='plot':
        path=old/'figure.spec.json';path.write_text(json.dumps(spec))
        resources.append({'relative_path':path.name,'kind':'spec','sha256':digest_file(path)})
    previous={'request_id':request['request_id'],'kind':kind,'state':'fulfilled',
        'request_hash':digest_of(request),'criteria_digest':request.get('criteria_digest'),
        'math_context_digest':context.digest,'source_dir':str(old),'resources':resources,
        'candidate_spec':spec,'spec_hash':digest_of(spec),'review':{'accepted':True},
        'validation':{'status':'accepted'},'media_review':{'status':'accepted'}}
    shutil.copytree(old_run,new_run)
    return content,approval,request,previous,old_run,new_run


def snapshot(root):
    return {str(path.relative_to(root)):path.read_bytes() for path in root.rglob('*') if path.is_file()}


@pytest.mark.parametrize('kind',['source_image','plot'])
@pytest.mark.parametrize('damage',[None,'missing','corrupt'])
def test_evidence_recovery_reads_only_copied_run(tmp_path,kind,damage):
    content,approval,request,previous,old_run,new_run=fixture(tmp_path,kind)
    local=new_run/'work/media/U/R';before=snapshot(old_run);frozen=deepcopy(previous)
    if damage=='missing':(local/'figure.png').unlink()
    if damage=='corrupt':(local/'figure.png').write_bytes(b'corrupted local bytes')
    with resource_run_root(new_run):
        result=execution.execute_static(request,content=content,approval=approval,
            previous=previous,out_dir=local,evidence_only=True)
    if damage:
        assert result['state']=='failed',result
        assert not result['resources']
    else:
        assert result['state']=='rendered',result
        assert Path(result['source_dir'])==local
        assert all(key not in result for key in ('validation','review','media_review'))
        (Path(result['source_dir'])/'.review-proof').write_text('new run evidence only')
    assert snapshot(old_run)==before
    assert previous==frozen


@pytest.mark.parametrize('damage',[None,'missing','corrupt'])
def test_frozen_plot_spec_repair_reads_and_writes_only_copied_run(tmp_path,monkeypatch,damage):
    content,approval,request,previous,old_run,new_run=fixture(tmp_path,'plot')
    local=new_run/'work/media/U/R';before=snapshot(old_run)
    if damage=='missing':(local/'figure.spec.json').unlink()
    if damage=='corrupt':(local/'figure.spec.json').write_text('{}')
    ticket=technical_ticket(unit_id='U',artifact_id='media:'+request['request_id'],
        artifact_hash=previous['spec_hash'],problem='small label',source=content['body_markdown'],
        owner='visual_renderer',kind='visual_layout',allowed_paths=('/spec/layout/font_size',),
        rule='LABEL_SIZE',action='increase label size',expected='readable label').as_dict()
    calls=[]
    class Client:
        def chat_json(self,messages,*,tag):
            calls.append(tag)
            return {'data':{'patches':[{'schema_version':'MediaPatchV2','request_id':request['request_id'],
                'base_spec_hash':previous['spec_hash'],'ticket_id':ticket['ticket_id'],
                'operations':[{'op':'replace','path':'/layout/font_size','value':28}]}]}}
    def rasterize(svg,path,**kwargs):Image.new('RGB',(800,500),'orange').save(path)
    monkeypatch.setattr(execution,'rasterize_svg',rasterize)
    with resource_run_root(new_run):
        result=execution.execute_static(request,content=content,approval=approval,
            previous=previous,out_dir=Path(previous['source_dir']),repair_context=[ticket],client=Client())
    if damage:
        assert result['state']=='failed',result
        assert calls==[]
    else:
        assert result['state']=='rendered',result
        assert Path(result['source_dir'])==local
        assert result['candidate_spec']['layout']['font_size']==28
        assert len(calls)==1
        assert all((local/resource['relative_path']).is_file() for resource in result['resources'])
    assert snapshot(old_run)==before


@pytest.mark.parametrize('kind',['source_image','plot'])
def test_static_stage_rebinds_prior_row_before_cache_validation_and_failure_persistence(tmp_path,monkeypatch,kind):
    from aiforstudy.pipeline import media_stages as stage
    from aiforstudy.core.jsonio import write_json_atomic
    from aiforstudy.core.review_mode import review_override
    from aiforstudy.contracts.artifact import ArtifactRef
    from test_media_plan_stage import ctx
    content,approval,request,previous,old_run,new_run=fixture(tmp_path,kind)
    local=new_run/'work/media/U/R';before=snapshot(old_run)
    context=ctx(new_run/'work','figures')
    previous.update(generation_dependency_hash='generation',review_dependency_hash='review',candidate_attempt=3)
    plan={'content_hash':'content','requests':[request],'decisions':[]}
    write_json_atomic(stage._path(context,'figures'),{'payload':{'requests':[previous]}})
    monkeypatch.setattr(stage,'_load_content',lambda _: (content,approval))
    monkeypatch.setattr(stage,'_load',lambda *_:plan)
    monkeypatch.setattr(stage,'_capabilities',lambda _: {'kinds':[kind],'source_assets':{}})
    monkeypatch.setattr(stage,'validate_requirements',lambda *a,**k:None)
    monkeypatch.setattr(stage,'resource_dependencies',lambda *a,**k:{'generation_dependency_hash':'generation','review_dependency_hash':'review'})
    monkeypatch.setattr(stage,'_client',lambda *a,**k:object())
    monkeypatch.setattr(stage,'_persisted_tickets',lambda *a,**k:{})
    monkeypatch.setattr(stage,'_tickets',lambda *a,**k:([],(),()))
    monkeypatch.setattr(stage,'_plan_outcome',lambda *a,**k:{'status':'unverified','reasons':[]})
    observed=[];emitted=[]
    def check_manifest(plan,manifest):
        observed.append(deepcopy(manifest['requests'][0]))
        # Exercise the real failure path: it must persist the local binding too.
        raise RuntimeError('offline injected review failure')
    def emit(ctx,name,payload,kind,inputs):
        emitted.append(deepcopy(payload))
        return ArtifactRef(book_id='B',kind=kind,logical_key='unit:U',path=stage._path(ctx,name))
    monkeypatch.setattr(stage,'validate_manifest',check_manifest)
    monkeypatch.setattr(stage,'_emit',emit)
    with resource_run_root(new_run),review_override(True):
        stage.figures_stage(context)
    assert len(observed)==1
    assert Path(observed[0]['source_dir'])==local
    assert len(emitted)==1
    row=emitted[0]['requests'][0]
    assert Path(row['source_dir'])==local
    assert row['candidate_attempt']==3
    assert row['validation']['ok'] is False
    assert 'review' not in row and 'media_review' not in row
    assert snapshot(old_run)==before
