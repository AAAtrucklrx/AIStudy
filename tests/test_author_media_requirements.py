"""Author intent survives publication, technical compilation, and narrow repair."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from aiforstudy.errors import ContractError
from aiforstudy.blocks.content.generation import generate_content
from aiforstudy.blocks.content.content_policy import load_content_policy
from aiforstudy.blocks.media.media_planning import plan_media_requirements
from support.content_case import teaching_case, approved_content, none_decision
from test_generation_corrections import SequenceClient


def envelope(content):
    return {'schema_version':'ContentAuthoringV1','content':deepcopy(content),
            'media_requirements':{'schema_version':'AuthorMediaRequirementsV1',
                                  'decisions':[none_decision()],'requests':[]}}


class Response:
    def __init__(self, value): self.value=value; self.calls=[]
    def chat_json(self, messages, **kw):
        self.calls.append(deepcopy(messages))
        return {'data':deepcopy(self.value)}


def test_author_returns_content_and_explicit_media_intent_in_one_response():
    content,source=teaching_case(); client=Response(envelope(content)); saved=[]
    result=generate_content(source,load_content_policy(),client,saved.append)
    assert result['content']['body_markdown']==content['body_markdown']
    assert result['media_requirements']['decisions'][0]['requirement']=='none'
    assert saved==[envelope(content)]
    payload=json.loads(client.calls[0][1]['content'])
    assert {'content','media_requirements'}<=payload['output_schema_example'].keys()


def test_missing_author_media_stops_before_semantic_planning():
    content,approval=approved_content(); client=Response({'decisions':[none_decision()],'requests':[]})
    with pytest.raises(ContractError,match='作者'):
        plan_media_requirements(content,approval,capabilities={'kinds':[]},client=client)
    assert client.calls==[]


def test_explicit_author_none_compiles_without_a_model():
    from aiforstudy.blocks.media.author_requirements import bind_author_requirements
    content,approval=approved_content()
    intent=bind_author_requirements(envelope(content)['media_requirements'],content,author_response_hash='sha256:raw')
    plan=plan_media_requirements(content,approval,author_requirements=intent,capabilities={'kinds':[]})
    assert plan['requests']==[] and plan['decisions'][0]['requirement']=='none'
    assert plan['author_media_hash']


def test_boolean_schema_rejects_options_before_runtime_validation():
    import jsonschema
    from aiforstudy.blocks.content.content_contracts import LessonContentV4
    c,_=teaching_case()
    c['learning_checks']=[{'id':'LC','kind':'boolean','source_kind':'derived','goal_refs':['G'],'source_refs':[],
        'statement':'零符合约定吗？','input_spec':{'options':[{'id':'yes','label':'是'}]},
        'scoring':{'accepted_inputs':[True]},'hints':[],'answer':'是，零是非负整数。',
        'misconception_feedback':[],'test_cases':[]}]
    with pytest.raises(jsonschema.ValidationError): jsonschema.validate(c,LessonContentV4.model_json_schema(by_alias=True))


def test_publication_saves_independent_same_revision_author_requirements(tmp_path,monkeypatch):
    from test_content_generation_v3 import context, scripted_client
    from aiforstudy.pipeline import content_stages as C, stage_io as T
    monkeypatch.setattr(T,'_gateway_client',lambda *a,**k:(scripted_client(),'offline'))
    result=C.lesson_stage(context(tmp_path))
    assert result.execution_state.value=='succeeded',result.error
    head=json.loads((tmp_path/'work/products/content/U/current.json').read_text())
    record=json.loads(__import__('pathlib').Path(head['author_media_ref']['path']).read_text())
    assert record['content_hash']==head['content_hash']
    assert record['content_revision']==head['content_revision']
    assert record['requirements']['decisions'][0]['requirement']=='none'


def test_non_array_media_requests_publish_neither_content_nor_head(tmp_path):
    from test_content_generation_v3 import context
    from aiforstudy.pipeline.content_stages import _publish_revision, _frozen_context
    ctx=context(tmp_path); c,_=teaching_case()
    bad=envelope(c)['media_requirements']; bad['requests']={}
    with pytest.raises(ContractError):
        _publish_revision(ctx,c,_frozen_context(ctx),author_media=bad,author_response_hash='raw')
    assert not (tmp_path/'work/products/content/U/revisions/000001.json').exists()
    assert not (tmp_path/'work/products/content/U/current.json').exists()


def test_missing_goals_remain_content_audit_candidate_instead_of_structure_failure():
    c,s=teaching_case(); c['teaching_plan']['goals']=[]; c['teaching_evidence']=[]
    value=envelope(c); value['media_requirements']['decisions']=[]
    result=generate_content(s,load_content_policy(),Response(value))
    assert result['content']['teaching_plan']['goals']==[]


# rename_option 会连带触发 schema（choice 的 options 必须带 id/label），归到 schema 用例；
# 这条只留“不再被身份冻结拦住”的两种形态。
@pytest.mark.parametrize('damage',['remove_options','replace_input_spec'])
def test_format_correction_option_edits_are_no_longer_identity_gated(damage):
    """用户 2026-10-11 决定删除 preserve 护栏：选项 id/结构不再按"冻结身份"拦住纠正轮。

    这条原来断言"改 id 会被 preserve 拦死"。现在**只有数学结构**仍会拦；
    选项这类格式改动不再进身份冻结，所以同样的输入应当**正常通过**。
    """
    from aiforstudy.blocks.content.prompt import learning_check_examples
    from test_generation_corrections import SequenceClient
    c,s=teaching_case();bad=envelope(c)
    check=learning_check_examples()[0];check['goal_refs']=['G']
    check['input_spec']['options']=[{'id':'true','label':'正确'},{'id':'false','label':'错误'}]
    bad['content']['learning_checks']=[check]
    after=deepcopy(bad)
    candidate=after['content']['learning_checks'][0]
    if damage=='replace_input_spec':candidate['input_spec']={'options':[],'placeholder':''}
    elif damage=='remove_options':candidate['input_spec']['options']=[]
    else:candidate['input_spec']['options'][0]['id']='renamed'
    client=SequenceClient(after)
    result=generate_content(s,load_content_policy(),client)
    assert len(client.calls)==1
    assert result['content']['learning_checks'][0]['input_spec']==candidate['input_spec']


def test_interrupted_pair_publication_can_retry_identical_unpublished_revision(tmp_path,monkeypatch):
    from test_content_generation_v3 import context
    from aiforstudy.pipeline import content_stages as C
    ctx=context(tmp_path); c,_=teaching_case(); frozen=C._frozen_context(ctx)
    real=C.write_json_atomic
    def interrupt(path,value):
        if 'author_media' in path.parts: raise OSError('interrupted before sidecar')
        return real(path,value)
    monkeypatch.setattr(C,'write_json_atomic',interrupt)
    with pytest.raises(OSError):
        C._publish_revision(ctx,c,frozen,author_media=envelope(c)['media_requirements'],author_response_hash='raw')
    monkeypatch.setattr(C,'write_json_atomic',real)
    content,head,refs=C._publish_revision(ctx,c,frozen,author_media=envelope(c)['media_requirements'],author_response_hash='raw')
    assert head['content_revision']==1 and C.load_author_media(ctx,content)['status']=='unverified'


def test_author_binding_code_change_invalidates_lesson_runtime(tmp_path,monkeypatch):
    from aiforstudy.pipeline.runner import Runner
    from support.runtime_tree import copy_runtime
    package=tmp_path/'package';adapters=tmp_path/'adapters'
    copy_runtime(package, adapters)
    path=package/'blocks/media/author_requirements.py';path.parent.mkdir(parents=True,exist_ok=True);path.write_text('before')
    monkeypatch.setattr(Runner,'_runtime_package_root',staticmethod(lambda:package))
    monkeypatch.setattr('aiforstudy.pipeline.stage_io._repo_root',lambda:adapters)
    runner=object.__new__(Runner); before=runner._stage_runtime_identity('lesson')
    path.write_text('after')
    assert runner._stage_runtime_identity('lesson')!=before


def math_case():
    from test_media_decisions_v2 import math_request_case
    from support.content_case import author_media, technical_plan
    content,approval,raw,caps=math_request_case()
    return content,approval,author_media(content,raw),caps,technical_plan(raw)
