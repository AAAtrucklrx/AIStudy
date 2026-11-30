"""One versioned projection owns every lesson input readable by maker and worker."""
from copy import deepcopy
import json

import pytest

from aiforstudy.blocks.media.math_context import ApprovedMathContext
from aiforstudy.blocks.media.media_context import focused_media_context
from aiforstudy.blocks.media.code_generation import media_code_prompt
from aiforstudy.core.digest import digest_of
from aiforstudy.core.review_mode import review_mode
from test_remaining_rules_20261016 import LESSON, APPROVAL, _media_request


def case():
    content, approval = deepcopy(LESSON), deepcopy(APPROVAL)
    content.update(book_id='B', summary='Unrelated summary', math_models=[
        {'model_id':'M', 'objects':[{'value':1}]}, {'model_id':'OTHER','objects':[{'value':9}]}],
        teaching_plan={'goals':[{'id':'G','statement':'Relevant condition'}, {'id':'OTHER','statement':'Other goal'}],
                       'claims':[{'id':'K','statement':'Relevant claim'}]})
    request = _media_request(anchor_text='关于实轴对称')
    request.update(math_model_refs=[{'model_id':'M','digest':'sha256:original'}], object_refs=[],
        dependency_paths=[{'pointer':'/teaching_plan/goals/0','hash':'sha256:goal'},
                          {'pointer':'/examples/0/statement','hash':'sha256:example'}],
        source_refs=[{'kind':'approved_content','pointer':'/body_markdown','hash':'sha256:field'}])
    request['placement'].update(field_hash='sha256:field', span=[0,10], owner_id='U')
    return content, approval, request


def context(content, approval, request):
    with review_mode('balanced'):
        return ApprovedMathContext.from_content_binding(content, approval, request)


def test_pointer_hash_dependencies_select_actual_items_and_not_whole_teaching_plan():
    content, approval, request = case()
    focused = focused_media_context(content, approval, request)
    selected = {row['pointer']:row['content'] for row in focused['related_excerpts']}
    assert selected['/examples/0'] == content['examples'][0]
    assert selected['/teaching_plan/goals/0'] == content['teaching_plan']['goals'][0]
    assert '/teaching_plan' not in selected


def test_generation_input_is_versioned_immutable_copy_and_keeps_full_host_binding():
    content, approval, request = case()
    bound = context(content, approval, request)
    projected = bound.generation_input
    assert projected['schema_version'] == 'MediaGenerationInputV2'
    assert set(projected) == {'schema_version','review_mode','request','approved_content','approved_models'}
    assert bound.generation_digest == digest_of(projected)
    before = deepcopy(projected)
    projected['request']['caption'] = 'mutated by caller'
    content['body_markdown'] = 'mutated original'
    assert bound.generation_input == before
    assert bound.content_digest != digest_of(content, check=False)
    assert bound.request == request


@pytest.mark.parametrize('change', ['summary','approval','placement_hash','dependency_hash','source_hash','unselected_model'])
def test_pure_provenance_or_unread_values_do_not_change_maker_or_worker_inputs(change):
    content, approval, request = case()
    before = context(content, approval, request)
    if change == 'summary': content['summary'] = 'changed unrelated summary'
    if change == 'approval': approval.update(content_hash='sha256:new-full', revision=2, reviewer='different')
    if change == 'placement_hash': request['placement'].update(field_hash='sha256:changed', span=[12,22])
    if change == 'dependency_hash': request['dependency_paths'][0]['hash'] = 'sha256:changed'
    if change == 'source_hash': request['source_refs'][0]['hash'] = 'sha256:changed'
    if change == 'unselected_model': content['math_models'][1]['objects'][0]['value'] = 20
    after = context(content, approval, request)
    assert before.generation_input == after.generation_input
    assert before.generation_digest == after.generation_digest
    with review_mode('balanced'):
        messages = media_code_prompt(request, content=content, approval=approval)
    payload = json.loads(messages[-1]['content'])
    for key in ('request','approved_content','approved_models'):
        assert payload[key] == before.generation_input[key]
    assert payload['request_digest'] == digest_of(before.generation_input['request'])
    assert payload['approval'] == {}


@pytest.mark.parametrize('change', ['excerpt','outline','linked_entry','selected_model','dependency_item','condition','author_step'])
def test_every_actual_semantic_input_changes_generation_identity(change):
    content, approval, request = case()
    before = context(content, approval, request).generation_digest
    if change == 'excerpt': content['body_markdown'] = content['body_markdown'].replace('关于实轴对称','关于实轴对称，且模相同')
    if change == 'outline': content['explainables'][1]['what'] = '新的提纲事实。'
    if change == 'linked_entry': approval['reference_catalog']['entries'][0]['markdown'] = '修订的共轭条件'
    if change == 'selected_model': content['math_models'][0]['objects'][0]['value'] = 2
    if change == 'dependency_item': content['examples'][0]['steps'] = ['新增推导条件']
    if change == 'condition': content['teaching_plan']['goals'][0]['statement'] = 'Changed actual condition'
    if change == 'author_step': request['animation'] = {'steps':['新的作者步骤']}
    assert context(content, approval, request).generation_digest != before


def test_link_selection_follows_transitive_same_unit_excerpts_and_catalog_entries():
    content, approval, request = case()
    content['explainables'][0]['what'] += '再看[[EXAMPLE:EX1|例题]]。'
    content['examples'][0]['statement'] += '条件见[[CONCEPT:C-101|条件]]。'
    request['dependency_paths'] = []
    focused = focused_media_context(content, approval, request)
    assert '/examples/0' in {row['pointer'] for row in focused['related_excerpts']}
    assert {'C-8','C-101'} <= {row['id'] for row in focused['referenced_entries']}


def test_slicer_and_prompt_quality_contract_are_generation_components():
    from aiforstudy.pipeline.runtime_dependencies import CODE_GENERATION_COMPONENTS
    assert 'blocks/media/media_context.py' in CODE_GENERATION_COMPONENTS
    assert 'blocks/media/review_policy.py' in CODE_GENERATION_COMPONENTS
    assert 'blocks/audit/evidence.py' in CODE_GENERATION_COMPONENTS
    assert 'core/review_mode.py' in CODE_GENERATION_COMPONENTS


def test_selected_goal_claim_and_models_are_available_without_host_dependency_receipts():
    content, approval, request = case()
    request.update(dependency_paths=[], goal_refs=['G'], claim_ids=['K'])
    selected = {row['pointer']:row['content'] for row in
                context(content, approval, request).generation_input['approved_content']['related_excerpts']}
    assert selected['/teaching_plan/goals/0'] == content['teaching_plan']['goals'][0]
    assert selected['/teaching_plan/claims/0'] == content['teaching_plan']['claims'][0]
    assert '/teaching_plan/goals/1' not in selected


def test_catalog_conditions_follow_references_inside_selected_entries():
    content, approval, request = case()
    approval['reference_catalog']['entries'][0]['markdown'] += '条件见[[CONCEPT:C-102|定义域]]'
    entries = context(content, approval, request).generation_input['approved_content']['referenced_entries']
    assert {'C-8','C-102'} <= {row['id'] for row in entries}


@pytest.mark.parametrize('pointer', ['/missing','/examples/0/missing'])
def test_missing_source_value_conservatively_preserves_its_identity(pointer):
    content, approval, request = case()
    request['source_refs'] = [{'kind':'approved_content','pointer':pointer,'hash':'sha256:unknown-a'}]
    before = context(content, approval, request).generation_digest
    request['source_refs'][0]['hash'] = 'sha256:unknown-b'
    assert context(content, approval, request).generation_digest != before


def test_v2_worker_context_rejects_unhashed_provenance_and_unknown_protocol():
    from aiforstudy.blocks.media.code_runtime import _validate_program
    from aiforstudy.errors import ContractError
    content, approval, request = case()
    projected = context(content, approval, request).generation_input
    with review_mode('balanced'):
        for key, value in [('approval',approval), ('full_content',content), ('summary', 'unhashed')]:
            with pytest.raises(ContractError, match='generation input'):
                _validate_program({}, {**projected, key:value})
        with pytest.raises(ContractError, match='generation input'):
            _validate_program({}, {**projected, 'schema_version':'MediaGenerationInputV1'})


def test_actual_worker_review_mode_is_inside_versioned_prompt_and_generation_identity():
    content, approval, request = case()
    bound = context(content, approval, request)
    with review_mode('balanced'):
        balanced = bound.generation_input
        payload = json.loads(media_code_prompt(request, content=content, approval=approval)[-1]['content'])
        assert balanced['review_mode'] == payload['review_mode'] == 'balanced'
        first = bound.generation_digest
    with review_mode('json_only'):
        # An existing context remains frozen even after its caller changes mode.
        assert bound.generation_input['review_mode'] == 'balanced'
        another = ApprovedMathContext.from_content_binding(content, approval, request)
        assert another.generation_input['review_mode'] == 'json_only'
        assert another.generation_digest != first


@pytest.mark.parametrize('pointer', ['/missing','/examples/0/missing'])
def test_missing_dependency_value_preserves_receipt_conservatively(pointer):
    content, approval, request = case()
    request['dependency_paths'] = [{'pointer':pointer,'hash':'sha256:unknown-a'}]
    before = context(content, approval, request).generation_digest
    request['dependency_paths'][0]['hash'] = 'sha256:unknown-b'
    assert context(content, approval, request).generation_digest != before


@pytest.mark.parametrize('mode', ['full','balanced','json_only'])
def test_real_executor_rebinds_changed_field_receipts_without_rejecting_cached_program(tmp_path, monkeypatch, mode):
    from aiforstudy.blocks.media.code_execution import execute_code
    from aiforstudy.blocks.media import code_runtime
    from aiforstudy.blocks.content.review_outcome import content_identity
    from test_media_code_contracts import approved_case
    from test_media_code_execution import mock_runtime
    content, approval, request, program = approved_case()
    content['body_markdown'] += '\n\n相邻段。\n\n第三段。\n\n无关段落的固定提纲。旧尾部。'
    approval = content_identity(content, approval.get('reference_catalog', {'entries':[]}), policy_digest=approval['policy_digest'])
    request['placement']['field_hash'] = digest_of(content['body_markdown'])
    for rows in (request['dependency_paths'], request['source_refs']):
        for row in rows:
            if row.get('pointer') == '/body_markdown': row['hash'] = digest_of(content['body_markdown'])
    calls = mock_runtime(monkeypatch, program)
    if mode == 'balanced':
        from aiforstudy.blocks.media import validation
        review = validation.validate_media
        def verified_review(*args, **kwargs):
            report = review(*args, **kwargs)
            report['review_outcome'] = {'status':'verified','reasons':[],
                                        'review_mode':'balanced','review_status':'completed'}
            return report
        monkeypatch.setattr(validation, 'validate_media', verified_review)
    captured = []
    render = code_runtime.render_generated_code
    def record_worker_input(*args, **kwargs):
        captured.append(deepcopy(kwargs['context']))
        return render(*args, **kwargs)
    monkeypatch.setattr(code_runtime, 'render_generated_code', record_worker_input)
    with review_mode(mode):
        before = ApprovedMathContext.from_content_binding(content, approval, request)
        first = execute_code(request, content=content, approval=approval, out_dir=tmp_path,
                             client=object(), reviewer=object())
        assert captured == [before.generation_input]
        assert set(captured[0]) == {'schema_version','review_mode','request','approved_content','approved_models'}
        content['body_markdown'] = content['body_markdown'].replace('旧尾部。', '新尾部。')
        content['summary'] += '全文摘要变化。'
        approval = content_identity(content, approval.get('reference_catalog', {'entries':[]}), policy_digest=approval['policy_digest'])
        request['placement']['field_hash'] = digest_of(content['body_markdown'])
        for rows in (request['dependency_paths'], request['source_refs']):
            for row in rows:
                if row.get('pointer') == '/body_markdown': row['hash'] = digest_of(content['body_markdown'])
        after = ApprovedMathContext.from_content_binding(content, approval, request)
        assert before.generation_input == after.generation_input
        assert before.digest != after.digest
        second = execute_code(request, content=content, approval=approval, out_dir=tmp_path,
                              client=object(), reviewer=object(), previous=first)
    assert second['state'] == 'fulfilled'
    assert second['candidate_spec'] == program
    assert second['math_context_digest'] == after.digest != first['math_context_digest']
    assert calls['generate'] == 1 and calls['render'] == ['final']
    assert calls['review'] == (0 if mode == 'json_only' else 2)
