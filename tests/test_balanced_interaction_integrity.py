"""Real interaction stage → persisted product → ReaderSnapshot, no paid transport."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiforstudy.core.digest import digest_of
from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.core.review_mode import review_mode
from aiforstudy.blocks.content.content_contracts import parse_content
from aiforstudy.blocks.content.review_outcome import content_identity
from aiforstudy.blocks.render.diagnostics import build_reader_snapshot
from test_content_v4_reader_contract import candidate, catalog
from support.content_case import no_media_requirements


def interaction_run(tmp_path, monkeypatch, damage=None, *, two=False, assigned=True):
    from aiforstudy.pipeline import media_stages as stages
    content=candidate(); content.update(unit_id='U',book_id='test-book')
    content['body_markdown']='阅读解释并观察关系。[[EXPLAIN:F]]'
    content['explainables'][0].update(name='等值线正交',markdown='共轭调和函数的等值线：$f(z)=z^2$，$u=x^2-y^2$，$v=2xy$。拖动交点看切线。')
    content['teaching_plan']['goals'][0]['observable_task']='移动交点观察共轭调和等值线的正交关系'
    content['teaching_evidence']=[{'goal_id':'G','purpose':'derivation','reader_pointer':'/explainables/0/markdown','claim_refs':['K']}]
    if two:
        content['explainables'].append({**deepcopy(content['explainables'][0]),'id':'F2',
            'markdown':content['explainables'][0]['markdown'].replace('拖动交点看切线。','移动第二个交点看切线。')})
        content['body_markdown']+=' [[EXPLAIN:F2]]'
        content['teaching_plan']['goals'].append({**deepcopy(content['teaching_plan']['goals'][0]),'id':'G2'})
        content['teaching_evidence'].append({'goal_id':'G2','purpose':'derivation','reader_pointer':'/explainables/1/markdown','claim_refs':['K']})
    content=parse_content(content).as_dict()
    identity=content_identity(content,catalog(),policy_digest='sha256:policy')
    decision={'target_id':'G','goal_id':'G','requirement':'required' if assigned else 'none',
        'handled_by':'interaction' if assigned else 'media','request_ids':[],
        'reason':'移动交点观察变化','benefit':'观察正交关系','cost':'需要操作','text_alternative':'正文描述局部关系'}
    if not two:
        requirements=no_media_requirements(content,identity,capabilities={'kinds':[],'interaction':True},decision=decision)
    if two:
        # Preserve the host-produced plan identity while adding the second authored delegation.
        from support.content_case import author_media, reviewed_plan
        from aiforstudy.blocks.media.media_planning import plan_media_requirements
        raw={'decisions':[decision,{**decision,'target_id':'G2','goal_id':'G2'}],'requests':[]}
        requirements=reviewed_plan(content,plan_media_requirements(content,identity,
            capabilities={'kinds':[],'interaction':True},author_requirements=author_media(content,raw)))
    models=[]
    for index,target in enumerate(['G','G2'] if two else ['G']):
        anchor='拖动交点看切线。' if index==0 else '移动第二个交点看切线。'
        models.append({'id':f'M-0{index+1}','target_id':target,'template':'harmonic-contours','kind':'svg',
            'title':'移动交点','binds_to':target,'why_here':'观察目标中交点位置与两条切线之间的关系。',
            'anchor_hint':anchor,'params':{'initial_point':[1,1],'extent':3},
            'caption':'观察交点变化','fallback_text':'在非原点处两条切线正交。',
            'placement':{'target_pointer':f'/explainables/{index}/markdown','owner_id':'F' if index==0 else 'F2',
                'step_id':'','anchor_text':anchor,'position':'after'}})
    if damage=='empty': models=[]
    if damage=='missing': models=models[:1]
    if damage=='duplicate_target': models.append(deepcopy(models[0]))
    if damage=='duplicate_id': models[1]['id']=models[0]['id']
    if damage=='invalid_id': models[0]['id']=['unsafe']
    if damage=='null_id': models[0]['id']=None
    if damage=='invalid_template': models[0]['template']='invented-executable-template'
    if damage=='dead_state': models[0].update(template='vector-combination',params={'vectors':[[0,0]],'coefficients':[1]})
    if damage=='bad_binding': models[0]['binds_to']='unknown'
    if damage=='stale_anchor': models[0]['placement'].update(field_hash='old',span=[0,3])
    if damage=='wrong_owner': models[0]['placement']['owner_id']='other'
    if damage=='malformed_pointer': models[0]['placement']['target_pointer']=[]
    if damage=='wrong_field': models[0]['placement'].update(target_pointer='/body_markdown',owner_id='U')
    run=tmp_path/'run-test';work=run/'work'
    write_json_atomic(run/'state.json',{'book_id':'test-book','run_id':'run-test','status':'needs_review'})
    def save(stage,payload): write_json_atomic(work/'products'/stage/'U.json',{'payload':payload})
    save('lesson',{'content':content,'content_hash':digest_of(content)})
    save('text_audit',{'content_hash':digest_of(content),'content_identity':identity,
        'review_outcome':{'status':'unverified','reasons':['离线样本没有教学语义审核']},
        'review_document':{'reference_catalog':catalog().as_dict()}})
    save('media_plan',requirements)
    save('figures',{'content_hash':digest_of(content),'requirements_hash':digest_of(requirements),'requests':[]})
    client=SimpleNamespace(calls=0)
    def chat(messages,**kwargs):
        client.calls+=1
        return {'data':{'models':deepcopy(models)}}
    client.chat_json=chat
    monkeypatch.setattr(stages,'_load_content',lambda ctx:(content,identity))
    monkeypatch.setattr(stages,'_load_author_media',lambda *a,**k:requirements['author_media'])
    monkeypatch.setattr(stages,'_capabilities',lambda ctx:{'kinds':[],'interaction':True})
    monkeypatch.setattr(stages,'_client',lambda *a,**k:client)
    context=SimpleNamespace(node=SimpleNamespace(stage='interaction',scope_key='U',node_id='interaction:U'),
        context=SimpleNamespace(book_id='test-book',revision='source',parse=tmp_path),
        workspace=SimpleNamespace(root=Path(__file__).resolve().parents[1]),
        services=SimpleNamespace(store=SimpleNamespace(work=work,run_id=run.name),
            cancel=SimpleNamespace(checkpoint=lambda:None),control=SimpleNamespace(check=lambda:None)),repair_batch=None)
    return stages,context,run,content,client


def snapshot(run,tmp_path):
    report=build_reader_snapshot(run,unit_ids=['U'],out_dir=tmp_path/'reader',require_complete_units=True)
    data=json.loads((Path(report['output_dir'])/'data/data.js').read_text().split('=',1)[1].strip().rstrip(';'))
    return report,data


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
@pytest.mark.parametrize('damage',['empty','missing','duplicate_target','duplicate_id','invalid_id',
    'invalid_template','dead_state','bad_binding','stale_anchor','wrong_owner','wrong_field','malformed_pointer'])
def test_assignment_errors_persist_and_route_repair_without_losing_text(tmp_path,monkeypatch,mode,damage):
    stages,ctx,run,content,client=interaction_run(tmp_path,monkeypatch,damage,two=True)
    with review_mode(mode):
        result=stages.interaction_stage(ctx)
        payload=read_json(run/'work/products/interaction/U.json')['payload']
        assert result.execution_state.value=='succeeded',result.error
        assert payload['report']['ok'] is False,payload
        assert result.repair_requests and result.repair_routes
        assert payload['tickets'][0]['owner']=='interaction'
        assert result.repair_routes[0]['target_artifact_kind']=='interaction_spec'
        assert payload['review_outcome']['status']!='verified'
        report,data=snapshot(run,tmp_path)
    assert next(b['raw_text'] for b in data['units']['U']['reader_document']['blocks'] if b['json_pointer']=='/body_markdown')==content['body_markdown']
    assert report['production_accepted'] is False
    assert any(p['kind']=='interaction' for p in report['problems'])


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
@pytest.mark.parametrize('null_id',[False,True])
def test_usable_assignments_keep_review_separate_and_mount_exact_fields(tmp_path,monkeypatch,mode,null_id):
    stages,ctx,run,content,client=interaction_run(tmp_path,monkeypatch,'null_id' if null_id else None,two=True)
    with review_mode(mode):
        result=stages.interaction_stage(ctx)
        payload=read_json(run/'work/products/interaction/U.json')['payload']
        assert result.execution_state.value=='succeeded',result.error
        assert payload.get('report',{}).get('ok') is True,payload
        assert not result.repair_requests
        assert payload['review_outcome']['status']!='verified'
        assert len(payload['mounts'])==2
        if mode!='full':
            assert all(row['state']=='unverified' and row['structural_status']=='usable' for row in payload['results'])
            assert payload['review_status']=='not_run'
        report,data=snapshot(run,tmp_path)
    mounts=[m for m in data['units']['U']['reader_layout']['mounts'] if m['source_kind']=='interaction']
    assert {m['target_pointer'] for m in mounts}=={'/explainables/0/markdown','/explainables/1/markdown'}
    assert len(data['models'])==2
    assert all(m['resolved_block_id'] for m in mounts)
    assert next(b['raw_text'] for b in data['units']['U']['reader_document']['blocks'] if b['json_pointer']=='/body_markdown')==content['body_markdown']
    assert not any(p['kind']=='interaction' for p in report['problems'])


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
def test_no_delegation_has_no_model_call(tmp_path,monkeypatch,mode):
    stages,ctx,run,content,client=interaction_run(tmp_path,monkeypatch,assigned=False)
    with review_mode(mode): result=stages.interaction_stage(ctx)
    assert result.execution_state.value=='succeeded',result.error
    assert client.calls==0
    payload=read_json(run/'work/products/interaction/U.json')['payload']
    assert payload.get('report',{}).get('ok') is True
    assert payload['models']==payload['results']==payload['mounts']==[]


def test_browser_model_probe_reads_mount_registry_and_counts_checked_models(tmp_path):
    """The checker consumes the same ReaderMount→global model registration as the UI."""
    import subprocess
    source=Path(__file__).resolve().parents[1]/'src/aiforstudy/checks/browser_acceptance.cjs'
    script=tmp_path/'model-probe.cjs'
    script.write_text(r'''
const fs=require('fs'),vm=require('vm');
const source=fs.readFileSync(process.argv[2],'utf8');
const fn=source.slice(source.indexOf('function verifyHarmonicModels(unit)'),source.indexOf('/* ── T10 服务模式',source.indexOf('function verifyHarmonicModels(unit)')));
const context={window:{__DATA__:{units:{U:{reader_layout:{mounts:[
 {source_kind:'interaction',source_id:'U.M-01'}, {source_kind:'interaction',source_id:'U.M-02'}
]}}},models:{'U.M-01':{template:'harmonic-contours'},'U.M-02':{template:'harmonic-contours'}}}},document:{querySelectorAll:()=>[]}};
vm.createContext(context);vm.runInContext(fn,context);
console.log(JSON.stringify(vm.runInContext('verifyHarmonicModels("U")',context)));
''')
    import os, shutil
    node=os.environ.get('AIFS_BROWSER_NODE') or shutil.which('node')
    if not node: pytest.skip('model probe requires Node')
    output=subprocess.run([node,str(script),str(source)],text=True,capture_output=True,check=True)
    result=json.loads(output.stdout)
    assert result.get('checked_count')==2,result
    assert len(result['errors'])==2


def test_dead_template_sampler_is_not_bypassed_in_limited_modes(tmp_path,monkeypatch):
    from aiforstudy.pipeline.stage_io import _legacy
    from aiforstudy.blocks.interaction.spec import validate_assignment_coverage
    stages,ctx,run,content,client=interaction_run(tmp_path,monkeypatch)
    content['explainables'][0]['markdown']='用向量的线性组合观察两个系数怎样改变结果。'
    content['teaching_plan']['goals'][0]['observable_task']='观察向量的线性组合'
    raw={'id':'M-01','target_id':'G','template':'vector-combination','title':'零向量组合',
         'binds_to':'G','why_here':'观察系数变化是否改变向量结果。',
         'anchor_hint':content['explainables'][0]['markdown'],
         'params':{'vectors':[[0,0],[0,0]],'coefficients':[1,1]},
         'steps':[{'label':'初始','state':{'coefficients':[1,1]}},{'label':'改变系数','state':{'coefficients':[2,1]}}]}
    client.chat_json=lambda *a,**k:{'data':{'models':[raw]}}
    assignments=[{'target_id':'G','requirement':'required','handled_by':'interaction'}]
    requirements={'content_hash':digest_of(content),'decisions':assignments}
    for mode in ['balanced','json_only','full']:
        with review_mode(mode):
            actual=_legacy('model_generate').generate_assigned_models(content,assignments=assignments,
                client=client,unit_id='U',parse_dir=tmp_path,requirements_hash=digest_of(requirements))
            assert actual['results'][0]['state']=='failed'
            assert '状态' in actual['results'][0]['reason'],actual
            assert not validate_assignment_coverage(requirements,actual,digest_of(content),structural=True)['ok']


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
def test_sandbox_browser_mounts_two_goals_and_exercises_global_models(tmp_path,monkeypatch,mode):
    """Load the actual stage output; the production no-sandbox launcher is never used."""
    import subprocess
    stages,ctx,run,content,client=interaction_run(tmp_path,monkeypatch,two=True)
    with review_mode(mode):
        result=stages.interaction_stage(ctx)
        assert result.execution_state.value=='succeeded',result.error
        report,data=snapshot(run,tmp_path)
    script=tmp_path/'interaction-browser.cjs'
    script.write_text(r'''
const {chromium}=require(process.argv[2]),fs=require('fs');
(async()=>{
 const browser=await chromium.launch({executablePath:process.argv[3],headless:true,chromiumSandbox:true});
 try {
  const page=await browser.newPage({viewport:{width:1100,height:900}}),errors=[],external=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route(/^https?:/,route=>{external.push(route.request().url());route.abort()});
  await page.goto(process.argv[4]);
  await page.locator('[data-unit="U"]').first().click();
  await page.locator('.reader-document details').evaluateAll(es=>es.forEach(e=>e.open=true));
  const mounts=[];
  for(const [id,pointer] of [['U.M-01','/explainables/0/markdown'],['U.M-02','/explainables/1/markdown']]){
   const card=page.locator('figure[data-model-id="'+id+'"]');
   await card.locator('svg.harmonic-plot').waitFor();
   const before=await card.locator('[data-harmonic-value="u"]').innerText();
   await card.locator('input[data-axis="x"]').evaluate(e=>{e.value='2';e.dispatchEvent(new Event('input',{bubbles:true}))});
   const after=await card.locator('[data-harmonic-value="u"]').innerText();
   mounts.push({id,before,after,pointer:await card.evaluate(e=>e.closest('[data-reader-pointer]').dataset.readerPointer),
    source:await card.evaluate(e=>e.closest('[data-source-kind="interaction"]').dataset.sourceId)});
  }
  const text=fs.readFileSync(process.argv[5],'utf8');
  const fn=text.slice(text.indexOf('function verifyHarmonicModels(unit)'),text.indexOf('/* ── T10 服务模式',text.indexOf('function verifyHarmonicModels(unit)')));
  const probe=await page.evaluate('('+fn+')("U")');
  console.log(JSON.stringify({mounts,probe,errors,external}));
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    from aiforstudy.blocks.media.validation import display_runtime
    from aiforstudy.errors import CapabilityError
    try:
        chrome,node,modules=display_runtime(Path(__file__).resolve().parents[1])
    except CapabilityError as exc:
        pytest.skip(str(exc))
    checker=Path(__file__).resolve().parents[1]/'src/aiforstudy/checks/browser_acceptance.cjs'
    output=subprocess.run([str(node),str(script),str(modules),str(chrome),(Path(report['output_dir'])/'index.html').as_uri(),str(checker)],
        capture_output=True,text=True,timeout=45)
    assert output.returncode==0,output.stderr
    actual=json.loads(output.stdout)
    assert not actual['errors'] and not actual['external'],actual
    assert actual['probe']['checked_count']==2
    assert not actual['probe']['errors'],actual['probe']
    assert len(actual['probe']['results'])==2
    for i,row in enumerate(actual['mounts']):
        assert row['pointer']==f'/explainables/{i}/markdown'
        assert row['source']==row['id']
        assert float(row['before'])==0 and float(row['after'])==3


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
@pytest.mark.parametrize('invalid_id',[0,False,[],{}])
def test_falsey_non_text_model_ids_are_errors_not_default_id_requests(tmp_path,monkeypatch,mode,invalid_id):
    stages,ctx,run,content,client=interaction_run(tmp_path,monkeypatch)
    original=client.chat_json
    def response(*args,**kwargs):
        answer=original(*args,**kwargs)
        answer['data']['models'][0]['id']=deepcopy(invalid_id)
        return answer
    client.chat_json=response
    with review_mode(mode):
        result=stages.interaction_stage(ctx)
        payload=read_json(run/'work/products/interaction/U.json')['payload']
    assert result.execution_state.value=='succeeded',result.error
    assert payload['report']['ok'] is False
    assert payload['models']==[]
    assert result.repair_requests and result.repair_routes


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
def test_capability_preflight_without_goals_is_unavailable_not_a_structural_failure(mode):
    from aiforstudy.blocks.interaction.spec import interaction_capabilities
    with review_mode(mode):
        actual=interaction_capabilities({'unit_id':'U','body_markdown':'当前没有委派交互目标。'},transport_available=True)
    assert actual['available'] is False
    assert actual['targets']=={}


def test_reader_keeps_prose_when_persisted_interaction_pointer_has_invalid_type(tmp_path,monkeypatch):
    stages,ctx,run,content,_=interaction_run(tmp_path,monkeypatch)
    with review_mode('balanced'):
        stages.interaction_stage(ctx)
        path=run/'work/products/interaction/U.json'
        data=read_json(path)
        data['payload']['results'][0]['placement']['target_pointer']=[]
        write_json_atomic(path,data)
        report,reader=snapshot(run,tmp_path)
    assert any(problem['kind']=='interaction' for problem in report['problems'])
    assert next(b['raw_text'] for b in reader['units']['U']['reader_document']['blocks']
                if b['json_pointer']=='/body_markdown')==content['body_markdown']


@pytest.mark.parametrize('mode',['balanced','json_only'])
@pytest.mark.parametrize('omitted',['level','observable_task'])
def test_capability_does_not_require_optional_goal_metadata(mode,omitted):
    from aiforstudy.blocks.content.json_only import normalize_content
    from aiforstudy.blocks.interaction.spec import interaction_capabilities
    goal={'id':'G','level':'core','observable_task':'观察关系'}
    goal.pop(omitted)
    with review_mode(mode):
        content=normalize_content({'unit_id':'U','body_markdown':'正文正常。','teaching_plan':{'goals':[goal]}})
        result=interaction_capabilities(content,transport_available=False,reader_available=False)
    assert not result['available']
