"""Common executor cache decisions, independent of caller review mode shortcuts."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from aiforstudy.blocks.media.code_execution import execute_code
from aiforstudy.blocks.media import validation
from aiforstudy.core.digest import digest_file
from aiforstudy.core.jsonio import write_json_atomic
from aiforstudy.core.review_mode import review_mode
from test_media_code_contracts import approved_case
from test_media_code_execution import mock_runtime


@pytest.mark.parametrize('mode', ['full', 'balanced', 'json_only'])
@pytest.mark.parametrize('source', ['previous', 'disk', 'both'])
def test_common_cache_rechecks_review_dependency_without_new_candidate(tmp_path, monkeypatch, mode, source):
    c,a,request,program=approved_case()
    calls=mock_runtime(monkeypatch,program)
    original=validation.validate_media
    def review(*args,**kw):
        report=original(*args,**kw)
        report['review_outcome']={'status':'verified','review_mode':'balanced','review_status':'completed','reasons':[]}
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    with review_mode(mode):
        old=execute_code(request,dependencies=deps,**kw)
        if source=='previous': (tmp_path/'result.json').unlink()
        changed=execute_code(request,dependencies={**deps,'review_dependency_hash':'R2'},
            previous=old if source!='disk' else None,**kw)
    assert changed['review_dependency_hash']=='R2'
    assert changed['resources']==old['resources']
    assert len(changed['code_attempts'])==1
    assert calls=={'generate':1,'render':['final'],'review':0 if mode=='json_only' else 2}
    if mode=='json_only': assert changed['review_outcome']['status']=='unverified'


@pytest.mark.parametrize('status', ['fail','needs_review','timeout','unknown'])
def test_real_balanced_revalidation_revokes_persisted_pass_and_preserves_journals(tmp_path,monkeypatch,status):
    from PIL import Image
    from test_balanced_media_review import Reviewer, verdict
    c,a,request,program=approved_case()
    real_validate=validation.validate_media
    calls=mock_runtime(monkeypatch,program)
    monkeypatch.setattr(validation,'validate_media',real_validate)
    def capture(path,*,profiles,out_dir,**kw):
        out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
        p=out_dir/'display.png';Image.new('RGB',(20,20),'navy').save(p)
        return [{'image_path':str(p),'image_hash':digest_file(p),'profile_id':'desktop'}]
    monkeypatch.setattr(validation,'capture_display',capture)
    response=TimeoutError('offline timeout') if status=='timeout' else {'unexpected':True} if status=='unknown' else verdict(status)
    reviewer=Reviewer([verdict('pass'),response])
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        old=execute_code(request,dependencies=deps,**kw)
        assert old['state']=='fulfilled'
        new=execute_code(request,previous=old,dependencies={**deps,'review_dependency_hash':'R2'},**kw)
    assert new['state']!='fulfilled'
    assert new['review_outcome']['status']!='verified'
    assert new['review_dependency_hash']=='R2'
    assert new['validation']['review_identity']!=old['validation']['review_identity']
    assert calls['generate']==1 and calls['render']==['final']
    assert len(new['code_attempts'])==1
    assert json.loads((tmp_path/'result.json').read_text())['validation']==new['validation']
    journals=list(Path(old['source_dir']).glob('.validation/review-corrections-*.json'))
    assert len(journals)==2
    assert len(new['review_history'])==2


def test_balanced_same_identity_reuses_real_review_journal(tmp_path,monkeypatch):
    from PIL import Image
    from test_balanced_media_review import Reviewer, verdict
    c,a,request,program=approved_case();real_validate=validation.validate_media
    calls=mock_runtime(monkeypatch,program);monkeypatch.setattr(validation,'validate_media',real_validate)
    def capture(path,*,out_dir,**kw):
        out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
        p=out_dir/'display.png';Image.new('RGB',(20,20),'navy').save(p)
        return [{'image_path':str(p),'image_hash':digest_file(p),'profile_id':'desktop'}]
    monkeypatch.setattr(validation,'capture_display',capture)
    reviewer=Reviewer([verdict('pass')]);kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        old=execute_code(request,**kw);new=execute_code(request,previous=old,**kw)
    assert len(reviewer.calls)==1 and calls['generate']==1 and len(new['code_attempts'])==1


@pytest.mark.parametrize('mode',['full'])
def test_reviewed_draft_cannot_retain_pass_when_final_render_blocks(tmp_path,monkeypatch,mode):
    c,a,request,program=approved_case('animation')
    calls=mock_runtime(monkeypatch,program,final_blocked=True)
    fake=validation.validate_media
    def review(*args,**kw):
        report=fake(*args,**kw)
        report['review_outcome']={'status':'verified','review_mode':'balanced','review_status':'completed','reasons':[]}
        if calls['review']==1:
            report.update(ok=False,decision='needs_review',review_failure={'kind':'timeout'},
                issues=[{'code':'MEDIA_CALL_FAILED','message':'timeout'}])
            report['review_outcome']['status']='unverified'
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    with review_mode(mode):
        old=execute_code(request,**kw)
        assert old['render_profile']=='draft'
        new=execute_code(request,previous=old,evidence_only=True,**kw)
    assert calls=={'generate':1,'render':['draft','final'],'review':2}
    assert new['state']=='blocked' and new['render_profile']=='final'
    assert not (new.get('validation') or {}).get('ok')
    assert not new.get('resources')
    assert json.loads((tmp_path/'result.json').read_text())==new


@pytest.mark.parametrize('mode',['full','balanced'])
@pytest.mark.parametrize('damage',['missing','corrupt'])
def test_pending_review_bytes_are_checked_before_any_recovery_write(tmp_path,monkeypatch,mode,damage):
    from aiforstudy.errors import CapabilityError
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    fake=validation.validate_media
    def review(*args,**kw):
        report=fake(*args,**kw)
        report.update(ok=False,decision='needs_review',review_failure={'kind':'timeout'},
            issues=[{'code':'MEDIA_CALL_FAILED','message':'timeout'}],
            review_outcome={'status':'unverified','review_mode':'balanced','review_status':'incomplete','reasons':[]})
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    with review_mode(mode):
        old=execute_code(request,**kw)
        p=Path(old['source_dir'])/old['resources'][0]['relative_path']
        p.unlink() if damage=='missing' else p.write_bytes(b'corrupt')
        before=(tmp_path/'result.json').read_bytes()
        with pytest.raises(CapabilityError,match='待补审'):
            execute_code(request,previous=old,**kw)
    assert (tmp_path/'result.json').read_bytes()==before
    assert calls['generate']==1 and calls['render']==['final']


@pytest.mark.parametrize('bad',['{broken','[]','null','"old"'])
def test_corrupt_durable_result_never_falls_back_to_old_pass(tmp_path,monkeypatch,bad):
    from aiforstudy.errors import ContractError
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    old=execute_code(request,**kw)
    (tmp_path/'result.json').write_text(bad)
    with pytest.raises(ContractError,match='result.json'):
        execute_code(request,previous=old,**kw)
    assert (tmp_path/'result.json').read_text()==bad
    assert calls=={'generate':1,'render':['final'],'review':1}


def test_balanced_stage_disk_revalidation_uses_real_validator_and_journal(tmp_path,monkeypatch):
    from PIL import Image
    from test_balanced_media_review import Reviewer, verdict
    from test_media_code_execution import configure_stage
    c,a,request,program=approved_case();real_validate=validation.validate_media
    calls=mock_runtime(monkeypatch,program);monkeypatch.setattr(validation,'validate_media',real_validate)
    def capture(path,*,out_dir,**kw):
        out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
        p=out_dir/'display.png';Image.new('RGB',(20,20),'navy').save(p)
        return [{'image_path':str(p),'image_hash':digest_file(p),'profile_id':'desktop'}]
    monkeypatch.setattr(validation,'capture_display',capture)
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    stages,ctx=configure_stage(tmp_path,monkeypatch,c,a,request,deps)
    reviewer=Reviewer([verdict('pass'),verdict('needs_review')])
    monkeypatch.setattr(stages,'_client',lambda *a,**kw:reviewer)
    with review_mode('balanced'):
        stages.figures_stage(ctx)
        manifest=stages._path(ctx,'figures');old=json.loads(manifest.read_text())['payload']['requests'][0]
        assert old['state']=='fulfilled' and old['review_outcome']['status']=='verified'
        manifest.unlink()  # result.json is the sole durable producer state.
        deps['review_dependency_hash']='R2'
        result=stages.figures_stage(ctx)
    new=json.loads(manifest.read_text())['payload']['requests'][0]
    assert result.quality_state.value!='accepted' and new['review_outcome']['status']=='unverified'
    assert new['resources']==old['resources'] and len(new['code_attempts'])==1
    assert calls['generate']==1 and calls['render']==['final'] and len(reviewer.calls)==2
    assert len(new['review_history'])==2


def test_changed_review_failure_can_use_existing_bounded_code_repair_on_next_entry(tmp_path,monkeypatch):
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program);fake=validation.validate_media
    def review(*args,**kw):
        report=fake(*args,**kw);failed=calls['review']==2
        report.update(ok=not failed,decision='needs_review' if failed else 'accepted',
            issues=[{'code':'MEDIA_CRITERION_UNRESOLVED','message':'wrong endpoint'}] if failed else [],
            verdicts=[{'status':'fail','reason':'wrong endpoint','action':'fix endpoint'}] if failed else [],
            review_outcome={'status':'known_error' if failed else 'verified','review_mode':'balanced',
                'review_status':'completed','reasons':[]})
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    with review_mode('balanced'):
        old=execute_code(request,dependencies=deps,**kw)
        deps['review_dependency_hash']='R2'
        failed=execute_code(request,previous=old,dependencies=deps,**kw)
        assert calls['generate']==1 and failed['review_outcome']['status']=='known_error'
        fixed=execute_code(request,previous=failed,dependencies=deps,**kw)
    assert fixed['state']=='fulfilled' and len(fixed['code_attempts'])==2
    assert calls=={'generate':2,'render':['final','final'],'review':3}
    assert len(fixed['review_history'])==3


def test_unknown_review_interruption_replays_reservation_without_redispatch(tmp_path,monkeypatch):
    from PIL import Image
    from aiforstudy.errors import Cancelled
    from test_balanced_media_review import Reviewer
    c,a,request,program=approved_case();real_validate=validation.validate_media
    calls=mock_runtime(monkeypatch,program);monkeypatch.setattr(validation,'validate_media',real_validate)
    def capture(path,*,out_dir,**kw):
        out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
        p=out_dir/'display.png';Image.new('RGB',(20,20),'navy').save(p)
        return [{'image_path':str(p),'image_hash':digest_file(p),'profile_id':'desktop'}]
    monkeypatch.setattr(validation,'capture_display',capture)
    reviewer=Reviewer([Cancelled('unknown after dispatch')]);kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        with pytest.raises(Cancelled): execute_code(request,**kw)
        saved=json.loads((tmp_path/'result.json').read_text())
        resumed=execute_code(request,previous=saved,**kw)
    assert len(reviewer.calls)==1 and calls['generate']==1 and calls['render']==['final']
    assert len(resumed['code_attempts'])==1 and resumed['code_attempts'][0]['state']=='needs_review'
    assert resumed['review_outcome']['status']=='unverified'
    assert 'automatic resend refused' in resumed['validation']['review_failure']['reason']


@pytest.mark.parametrize('failure',['network','unknown'])
def test_generation_interruption_preserves_original_candidate_accounting(tmp_path,monkeypatch,failure):
    from aiforstudy.blocks.media import code_generation
    from aiforstudy.errors import Cancelled
    from aiforstudy.pipeline.network_gate import NetworkPaused
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    def generate(*args,**kw):
        calls['generate']+=1
        if calls['generate']==1:
            raise NetworkPaused('offline network pause') if failure=='network' else Cancelled('unknown generation dispatch')
        return deepcopy(program)
    monkeypatch.setattr(code_generation,'generate_media_code',generate)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    with pytest.raises(Cancelled): execute_code(request,**kw)
    saved=json.loads((tmp_path/'result.json').read_text())
    resumed=execute_code(request,previous=saved,**kw)
    assert resumed['state']=='fulfilled' and calls['generate']==2
    assert len(resumed['code_attempts'])==(1 if failure=='network' else 2)
    if failure=='unknown': assert resumed['code_attempts'][0]['state']=='interrupted_unknown'


@pytest.mark.parametrize('mode',['full','balanced'])
@pytest.mark.parametrize('damage',['result_hash','outcome'])
def test_fulfilled_cache_requires_current_receipt_even_with_same_review_identity(tmp_path,monkeypatch,mode,damage):
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program);fake=validation.validate_media
    def review(*args,**kw):
        report=fake(*args,**kw)
        report['review_outcome']={'status':'verified','review_mode':'balanced','review_status':'completed','reasons':[]}
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    with review_mode(mode):
        old=execute_code(request,**kw)
        if damage=='result_hash': old['validation']['result_hash']='stale'
        else: old['validation'].update(ok=False,decision='needs_review')
        write_json_atomic(tmp_path/'result.json',old)
        new=execute_code(request,previous=old,**kw)
    assert new['state']=='fulfilled' and calls=={'generate':1,'render':['final'],'review':2}


def test_full_pending_protocol_waits_for_explicit_evidence_budget(tmp_path,monkeypatch):
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    old=execute_code(request,**kw)
    old.update(state='needs_review',reason='pending evidence')
    old['validation'].pop('review_identity',None)
    old['validation'].update(ok=False,decision='needs_review',verdicts=[],
        issues=[{'code':'MEDIA_REVIEW_EVIDENCE','message':'missing citation'}])
    write_json_atomic(tmp_path/'result.json',old)
    replay=execute_code(request,previous=old,**kw)
    assert replay==old and calls=={'generate':1,'render':['final'],'review':1}
    reviewed=execute_code(request,previous=old,evidence_only=True,**kw)
    assert reviewed['state']=='fulfilled' and calls=={'generate':1,'render':['final'],'review':2}


def test_legacy_pending_generation_cannot_reset_candidate_budget(tmp_path,monkeypatch):
    from aiforstudy.errors import CapabilityError
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    old=execute_code(request,**kw)
    old.update(state='needs_review',reason='pending evidence',code_generation_identity='legacy-full-input')
    old['validation'].update(ok=False,decision='needs_review',verdicts=[],
        issues=[{'code':'MEDIA_REVIEW_EVIDENCE','message':'missing citation'}])
    old['validation']['result_hash']=validation.result_digest(old)
    write_json_atomic(tmp_path/'result.json',old);before=(tmp_path/'result.json').read_bytes()
    with pytest.raises(CapabilityError,match='待补审'):
        execute_code(request,previous=old,**kw)
    assert (tmp_path/'result.json').read_bytes()==before
    assert calls=={'generate':1,'render':['final'],'review':1}


def test_interrupted_explicit_protocol_repair_keeps_original_ticket_issue(tmp_path,monkeypatch):
    from aiforstudy.errors import Cancelled
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    old=execute_code(request,**kw)
    old.update(state='needs_review',reason='pending citation')
    old['validation'].update(ok=False,decision='needs_review',verdicts=[],
        issues=[{'code':'MEDIA_REVIEW_EVIDENCE','message':'missing citation'}])
    write_json_atomic(tmp_path/'result.json',old)
    def interrupted(*a,**kw): raise Cancelled('unknown after evidence dispatch')
    monkeypatch.setattr(validation,'validate_media',interrupted)
    with pytest.raises(Cancelled): execute_code(request,previous=old,evidence_only=True,**kw)
    saved=json.loads((tmp_path/'result.json').read_text())
    assert saved['validation']['issues']==old['validation']['issues']
    assert saved['validation']['ok'] is False and saved['state']=='needs_review'


def test_generation_stop_does_not_bypass_review_upgrade_of_retained_pixels(tmp_path,monkeypatch):
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    old=execute_code(request,dependencies=deps,**kw)
    old['code_attempts'][-1].update(generation_stopped=True,failure_kind='shape')
    write_json_atomic(tmp_path/'result.json',old)
    new=execute_code(request,previous=old,dependencies={**deps,'review_dependency_hash':'R2'},**kw)
    assert new['review_dependency_hash']=='R2' and calls=={'generate':1,'render':['final'],'review':2}
    assert len(new['code_attempts'])==1


@pytest.mark.parametrize('failure',['blocked','cancelled'])
def test_initial_final_interruption_resumes_same_program_without_draft_authority(tmp_path,monkeypatch,failure):
    from aiforstudy.blocks.media import code_runtime
    from aiforstudy.errors import Cancelled
    c,a,request,program=approved_case('animation');calls=mock_runtime(monkeypatch,program)
    render=code_runtime.render_generated_code;enabled=[False]
    def render_once(*args,**kw):
        if kw['profile']=='final' and not enabled[0]:
            calls['render'].append('final')
            if failure=='cancelled': raise Cancelled('offline final worker interruption')
            return {'status':'blocked','resources':[],'reason':'offline final unavailable'}
        return render(*args,**kw)
    monkeypatch.setattr(code_runtime,'render_generated_code',render_once)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    if failure=='cancelled':
        with pytest.raises(Cancelled): execute_code(request,**kw)
    else: execute_code(request,**kw)
    saved=json.loads((tmp_path/'result.json').read_text())
    assert saved['render_profile']=='final' and not (saved.get('validation') or {}).get('ok')
    assert not saved.get('resources')
    enabled[0]=True
    new=execute_code(request,previous=saved,**kw)
    assert new['state']=='fulfilled' and new['render_profile']=='final'
    assert calls['generate']==1 and calls['render']==['draft','final','final']
    assert len(new['code_attempts'])==1


@pytest.mark.parametrize('mode',['full','balanced','json_only'])
def test_failed_byte_restoration_retains_program_for_next_resume(tmp_path,monkeypatch,mode):
    from aiforstudy.blocks.media import code_runtime
    c,a,request,program=approved_case();calls=mock_runtime(monkeypatch,program);fake=validation.validate_media
    def review(*args,**kw):
        report=fake(*args,**kw)
        report['review_outcome']={'status':'verified','review_mode':'balanced','review_status':'completed','reasons':[]}
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    with review_mode(mode):
        old=execute_code(request,**kw)
        (Path(old['source_dir'])/old['resources'][0]['relative_path']).unlink()
        render=code_runtime.render_generated_code
        def blocked(*a,**kw):
            calls['render'].append(kw['profile'])
            return {'status':'blocked','resources':[],'reason':'offline restore unavailable'}
        monkeypatch.setattr(code_runtime,'render_generated_code',blocked)
        failed=execute_code(request,previous=old,**kw)
        assert failed['render_profile']=='final' and failed['state']=='blocked'
        monkeypatch.setattr(code_runtime,'render_generated_code',render)
        restored=execute_code(request,previous=failed,**kw)
    assert restored['state']=='fulfilled' and calls['generate']==1
    assert len(restored['code_attempts'])==1 and calls['render']==['final','final','final']


@pytest.mark.parametrize('failure', ['fail', 'timeout', 'cancelled'])
def test_full_animation_revalidation_withdraws_nested_pass_before_dispatch(tmp_path, monkeypatch, failure):
    from aiforstudy.errors import Cancelled
    c,a,request,program=approved_case('animation');calls=mock_runtime(monkeypatch,program)
    fake=validation.validate_media;pending=[]
    def review(*args,**kw):
        report=fake(*args,**kw)
        if calls['review']==3:
            pending.append(json.loads((tmp_path/'result.json').read_text()))
            if failure=='cancelled': raise Cancelled('offline interrupted revalidation')
            report.update(ok=False,decision='needs_review',
                issues=[{'code':'MEDIA_CALL_FAILED' if failure=='timeout' else 'MEDIA_CRITERION_UNRESOLVED',
                         'message':failure}])
            if failure=='timeout': report['review_failure']={'kind':'timeout'}
        return report
    monkeypatch.setattr(validation,'validate_media',review)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=object())
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    old=execute_code(request,dependencies=deps,**kw)
    assert old['animation']['status']=='fulfilled'
    if failure=='cancelled':
        with pytest.raises(Cancelled):
            execute_code(request,previous=old,dependencies={**deps,'review_dependency_hash':'R2'},**kw)
        new=json.loads((tmp_path/'result.json').read_text())
    else:
        new=execute_code(request,previous=old,dependencies={**deps,'review_dependency_hash':'R2'},**kw)
    for row in [pending[0],new]:
        assert row['state']=='needs_review' and row['validation']['ok'] is False
        assert row['animation']['status']=='needs_review'
        assert row['animation']['math_report'] is None and row['animation']['frame_report'] is None
    assert new['resources']==old['resources'] and len(new['code_attempts'])==1
    assert calls=={'generate':1,'render':['draft','final'],'review':3}


def _real_balanced_cache_runtime(monkeypatch, program):
    """Keep validator/correction journals real; substitute external render/capture."""
    from PIL import Image
    real_validate=validation.validate_media;real_report=validation.validate_media_report
    calls=mock_runtime(monkeypatch,program);reviews=[]
    monkeypatch.setattr(validation,'validate_media_report',real_report)
    def review(*args,**kw):
        reviews.append(args[1]['source_dir'])
        return real_validate(*args,**kw)
    monkeypatch.setattr(validation,'validate_media',review)
    real_targets=validation._substantive_targets
    def targets(request,row,base,workspace_root):
        if request['kind']!='animation': return real_targets(request,row,base,workspace_root)
        p=Path(base)/'sample.png';Image.new('RGB',(20,20),'navy').save(p)
        resource=row['resources'][0]
        return [({'relative_path':resource['relative_path'],'sha256':resource['sha256']},p)],[]
    monkeypatch.setattr(validation,'_substantive_targets',targets)
    def capture(path,*,out_dir,**kw):
        out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
        p=out_dir/'display.png';Image.new('RGB',(20,20),'navy').save(p)
        return [{'image_path':str(p),'image_hash':digest_file(p),'profile_id':'desktop'}]
    monkeypatch.setattr(validation,'capture_display',capture)
    return calls,reviews


def test_balanced_animation_same_identity_does_not_repeat_validator(tmp_path,monkeypatch):
    from test_balanced_media_review import Reviewer, verdict
    c,a,request,program=approved_case('animation')
    calls,reviews=_real_balanced_cache_runtime(monkeypatch,program)
    reviewer=Reviewer([verdict('pass')])
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        old=execute_code(request,**kw)
        new=execute_code(request,**kw)  # Only result.json supplies producer history.
        assert old['validation']['result_hash']==validation.result_digest(old)
        assert new['validation']==old['validation']
    assert len(reviews)==1 and len(reviewer.calls)==1
    assert calls['generate']==1 and calls['render']==['final']


@pytest.mark.parametrize('kind',['drawing','animation'])
@pytest.mark.parametrize('damage',['missing','corrupt'])
def test_real_balanced_timeout_damaged_bytes_cannot_reset_review_journal(tmp_path,monkeypatch,kind,damage):
    from test_balanced_media_review import Reviewer, verdict
    from aiforstudy.errors import CapabilityError
    c,a,request,program=approved_case(kind)
    calls,reviews=_real_balanced_cache_runtime(monkeypatch,program)
    reviewer=Reviewer([TimeoutError('offline timeout'),verdict('pass')])
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        old=execute_code(request,**kw)
        assert old['validation']['ok'] is None and old['validation']['review_failure']['kind']=='timeout'
        before=(tmp_path/'result.json').read_bytes()
        journals={str(p):p.read_bytes() for p in tmp_path.rglob('review-corrections-*.json')}
        path=Path(old['source_dir'])/old['resources'][0]['relative_path']
        path.unlink() if damage=='missing' else path.write_bytes(b'corrupt')
        with pytest.raises(CapabilityError,match='待补审'):
            execute_code(request,**kw)
    assert (tmp_path/'result.json').read_bytes()==before
    assert {str(p):p.read_bytes() for p in tmp_path.rglob('review-corrections-*.json')}==journals
    assert len(reviews)==1 and len(reviewer.calls)==1
    assert calls['generate']==1 and calls['render']==['final']


@pytest.mark.parametrize('kind',['drawing','animation'])
def test_balanced_pending_review_upgrade_with_intact_bytes_remains_allowed(tmp_path,monkeypatch,kind):
    from test_balanced_media_review import Reviewer, verdict
    c,a,request,program=approved_case(kind)
    calls,reviews=_real_balanced_cache_runtime(monkeypatch,program)
    reviewer=Reviewer([TimeoutError('offline timeout'),verdict('pass')])
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    deps={'generation_dependency_hash':'G','review_dependency_hash':'R1'}
    with review_mode('balanced'):
        old=execute_code(request,dependencies=deps,**kw)
        new=execute_code(request,previous=old,dependencies={**deps,'review_dependency_hash':'R2'},**kw)
    assert new['state']=='fulfilled' and new['review_dependency_hash']=='R2'
    assert new['resources']==old['resources'] and len(new['code_attempts'])==1
    assert len(reviews)==2 and len(reviewer.calls)==2
    assert calls['generate']==1 and calls['render']==['final']


def test_balanced_new_generation_does_not_restore_old_incomplete_evidence(tmp_path,monkeypatch):
    from test_balanced_media_review import Reviewer, verdict
    c,a,request,program=approved_case()
    calls,reviews=_real_balanced_cache_runtime(monkeypatch,program)
    reviewer=Reviewer([TimeoutError('offline timeout'),verdict('pass')])
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    deps={'generation_dependency_hash':'G1','review_dependency_hash':'R'}
    with review_mode('balanced'):
        old=execute_code(request,dependencies=deps,**kw)
        (Path(old['source_dir'])/old['resources'][0]['relative_path']).unlink()
        new=execute_code(request,previous=old,dependencies={**deps,'generation_dependency_hash':'G2'},**kw)
    assert new['state']=='fulfilled' and new['code_generation_identity']!=old['code_generation_identity']
    assert new['source_dir']!=old['source_dir'] and len(new['code_attempts'])==1
    assert calls['generate']==2 and calls['render']==['final','final']
    assert len(reviews)==2 and len(reviewer.calls)==2


@pytest.mark.parametrize('phase',['resources','capture'])
def test_balanced_pre_review_failure_can_restore_lost_bytes(tmp_path,monkeypatch,phase):
    from test_balanced_media_review import Reviewer, verdict
    c,a,request,program=approved_case()
    calls,reviews=_real_balanced_cache_runtime(monkeypatch,program)
    reviewer=Reviewer([verdict('pass')])
    method='_substantive_targets' if phase=='resources' else 'capture_display'
    original=getattr(validation,method)
    def unavailable(*a,**kw): raise RuntimeError('offline '+phase+' unavailable')
    monkeypatch.setattr(validation,method,unavailable)
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        old=execute_code(request,**kw)
        assert old['validation']['review_failure']['kind']==phase
        assert not reviewer.calls and not list(tmp_path.rglob('review-corrections-*.json'))
        (Path(old['source_dir'])/old['resources'][0]['relative_path']).unlink()
        monkeypatch.setattr(validation,method,original)
        new=execute_code(request,previous=old,**kw)
    assert new['state']=='fulfilled' and len(new['code_attempts'])==1
    assert calls['generate']==1 and calls['render']==['final','final']
    assert len(reviewer.calls)==1


def test_restored_bytes_are_persisted_before_unknown_balanced_review_dispatch(tmp_path,monkeypatch):
    from test_balanced_media_review import Reviewer, verdict
    from aiforstudy.blocks.media import code_runtime
    from aiforstudy.errors import Cancelled
    c,a,request,program=approved_case()
    calls,reviews=_real_balanced_cache_runtime(monkeypatch,program)
    render=code_runtime.render_generated_code
    def changing_render(*args,**kw):
        rendered=render(*args,**kw)
        for resource in rendered['resources']:
            path=Path(rendered['source_dir'])/resource['relative_path']
            path.write_bytes(('offline render '+str(len(calls['render']))).encode())
            resource['sha256']=digest_file(path)
        return rendered
    monkeypatch.setattr(code_runtime,'render_generated_code',changing_render)
    reviewer=Reviewer([verdict('pass'),Cancelled('unknown restored review dispatch'),verdict('pass')])
    kw=dict(content=c,approval=a,out_dir=tmp_path,client=object(),reviewer=reviewer)
    with review_mode('balanced'):
        old=execute_code(request,**kw)
        (Path(old['source_dir'])/old['resources'][0]['relative_path']).unlink()
        with pytest.raises(Cancelled,match='unknown restored review'):
            execute_code(request,**kw)
        pending=json.loads((tmp_path/'result.json').read_text())
        # The new bytes and their audit reservation must survive before retry.
        assert pending['resources'] and pending['resources']!=old['resources']
        assert pending['source_dir'].endswith('/restored') and pending['state']=='needs_review'
        assert pending['validation']['ok'] is False
        journals={str(p):p.read_bytes() for p in tmp_path.rglob('review-corrections-*.json')}
        new=execute_code(request,**kw)
    assert new['state']=='needs_review' and new['resources']==pending['resources']
    assert 'automatic resend refused' in new['validation']['review_failure']['reason']
    assert len(new['code_attempts'])==1 and calls['generate']==1 and calls['render']==['final','final']
    assert len(reviewer.calls)==2
    assert {str(p):p.read_bytes() for p in tmp_path.rglob('review-corrections-*.json')}==journals
