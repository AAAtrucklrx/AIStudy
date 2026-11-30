from types import SimpleNamespace
from pathlib import Path
import json
import pytest
from aiforstudy.core.digest import digest_of
from aiforstudy.errors import ContractError
from support.content_case import approved_content as fixture, Planner, none_decision, no_media_requirements, author_media


def ctx(tmp_path,stage):
    from support.content_case import teaching_case
    parse=tmp_path/'parse';parse.mkdir(exist_ok=True)
    config=tmp_path/'config';config.mkdir(exist_ok=True)
    (config/'capabilities.json').write_text(json.dumps({'browser_acceptance':{
        'playwright_module':str(Path(__file__).resolve().parents[1]/'node_modules/playwright')}}))
    (parse/'source.md').write_text(teaching_case()[1]['source_text'])
    (parse/'chapters.json').write_text(json.dumps({'lesson_units':[{'unit_id':'U','title':'记号约定','original_text':'source.md'}]}))
    return SimpleNamespace(node=SimpleNamespace(stage=stage,scope_key='U',node_id=stage+':U'),context=SimpleNamespace(book_id='B',revision='source',parse=parse),workspace=SimpleNamespace(root=tmp_path),services=SimpleNamespace(store=SimpleNamespace(work=tmp_path,run_id='test'),cancel=SimpleNamespace(checkpoint=lambda:None),control=SimpleNamespace(check=lambda:None)),repair_batch=None)


def test_no_media_stage_chain_reuses_text_review_without_resource_calls(tmp_path,monkeypatch):
    from aiforstudy.pipeline import media_stages as M
    content,approval=fixture()
    monkeypatch.setattr(M,'_load_content',lambda c:(content,approval))
    monkeypatch.setattr(M,'_load_author_media',lambda *a,**k:author_media(content))
    monkeypatch.setattr(M,'_capabilities',lambda c:{'kinds':[]})
    from aiforstudy.core.jsonio import write_json_atomic
    write_json_atomic(tmp_path/'products/text_audit/U.json', {'payload': {
        'content_hash': digest_of(content), 'review_outcome': {'status': 'verified', 'reasons': []}}})
    def forbidden(*args, **kwargs):
        raise AssertionError('empty media plan should not call a provider')
    monkeypatch.setattr(M, '_client', forbidden)
    assert M.media_plan_stage(ctx(tmp_path,'media_plan')).quality_state.value=='not_checked'
    assert M.figures_stage(ctx(tmp_path,'figures')).execution_state.value=='succeeded'
    assert M.audit_stage(ctx(tmp_path,'audit')).quality_state.value=='accepted'
    assert M.interaction_stage(ctx(tmp_path,'interaction')).quality_state.value=='not_checked'
    plan=json.loads((tmp_path/'products/media_plan/U.json').read_text())['payload']
    assert plan['requests']==[]
    audit = json.loads((tmp_path/'products/audit/U.json').read_text())['payload']
    assert audit['review_status'] == 'reused'
    assert audit['review_outcome']['status'] == 'verified'
    assert audit['approval'] is None


def test_stage_invalid_approval_never_creates_plan(tmp_path,monkeypatch):
    from aiforstudy.pipeline import media_stages as M
    def reject(c): raise ContractError('approval mismatch')
    monkeypatch.setattr(M,'_load_content',reject)
    outcome=M.media_plan_stage(ctx(tmp_path,'media_plan'))
    assert outcome.execution_state.value=='blocked'
    assert json.loads((tmp_path/'products/media_plan/U.json').read_text())['payload']['review_outcome']['status']=='missing'


def test_planner_receives_real_source_image_index(tmp_path,monkeypatch):
    from aiforstudy.pipeline import media_stages as M
    from aiforstudy.core.jsonio import write_json_atomic
    c=ctx(tmp_path,'media_plan'); c.context.parse=tmp_path/'parse'; c.context.parse.mkdir(exist_ok=True)
    picture=c.context.parse/'figure.png'
    from PIL import Image
    Image.new('RGB',(40,40),'blue').save(picture)
    write_json_atomic(c.context.parse/'images.json',{'images':[{'id':'IMG-1','file':'figure.png','caption':'教材圆图'}]})
    assets=M._source_assets(c)
    assert assets['source_images'][0]['asset_id']=='IMG-1'
    assert assets['source_images'][0]['file_hash'].startswith('sha256:')


def test_retired_arbitrary_svg_fails_before_any_spec_paid_call(tmp_path):
    from aiforstudy.blocks.media.execution import execute_static
    class Forbidden:
        def chat_json(self,*a,**k): raise AssertionError('paid before image preflight')
    row=execute_static({'request_id':'R','kind':'svg'},content={},out_dir=tmp_path,client=Forbidden(),reviewer=None)
    assert row['state']=='failed' and 'SVG/code is retired' in row['reason']


def test_incomplete_interaction_assignment_dispatches_own_repair(tmp_path,monkeypatch):
    from aiforstudy.pipeline import media_stages as M
    from aiforstudy.core.jsonio import write_json_atomic
    content,approval=fixture();monkeypatch.setattr(M,'_load_content',lambda c:(content,approval))
    monkeypatch.setattr(M,'_load_author_media',lambda *a,**k:author_media(content));monkeypatch.setattr(M,'_capabilities',lambda c:{'kinds':[]})
    decision=none_decision(); decision.update(requirement='required', handled_by='interaction')
    plan=no_media_requirements(content,approval,capabilities={'kinds':[], 'interaction':True},decision=decision)
    monkeypatch.setattr(M,'_load_author_media',lambda *a,**k:plan['author_media'])
    manifest={'schema_version':'MediaManifestV1','content_hash':approval['content_hash'],'requirements_hash':digest_of(plan),'requests':[]}
    from aiforstudy.blocks.media.media_manifest import approve_media
    media,_=approve_media(plan,manifest,approval)
    write_json_atomic(tmp_path/'products/media_plan/U.json',{'payload':plan});write_json_atomic(tmp_path/'products/figures/U.json',{'payload':manifest});write_json_atomic(tmp_path/'products/audit/U.json',{'payload':{'approval':media}})
    monkeypatch.setattr(M,'validate_requirements',lambda *a,**k:{'ok':True});monkeypatch.setattr(M,'_client',lambda *a,**k:object())
    from aiforstudy.pipeline import stage_io as T
    monkeypatch.setattr(T,'_legacy',lambda name:SimpleNamespace(generate_assigned_models=lambda *a,**k:{'models':[],'results':[]}))
    context=ctx(tmp_path,'interaction');context.context.parse=tmp_path
    outcome=M.interaction_stage(context)
    assert outcome.quality_state.value=='needs_review', outcome.error
    assert outcome.repair_requests and outcome.repair_routes[0]['target_artifact_kind']=='interaction_spec'
