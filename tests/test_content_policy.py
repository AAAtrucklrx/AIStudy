"""Production V4 policy cases and explicit rejection of historical V3 approval."""
import pytest
from aiforstudy.blocks.content import content_policy as policy
from aiforstudy.blocks.content.content_contracts import parse_content
from test_teaching_policy_v2 import teaching_case


def candidate():
    """Historical V3 reader fixture retained for read-only compatibility callers."""
    return {'_meta':{'schema_version':'3.0'},'book_id':'B','unit_id':'U','title':'约定',
        'body_markdown':r'设 $x\ne 0$。','annotations':[],'explainables':[],
        'examples':[],'concepts':[],'teaching_plan':{'claims':[],'steps':[]}}


def checked(c, source):
    return policy.check_content(c, source, policy.load_content_policy(source['learner_profile']))


def test_same_policy_for_all_roles_and_media_free_short_content():
    c, source=teaching_case();p=policy.load_content_policy(source['learner_profile'])
    for role in ('author','reviewer','repair'):
        prompt=policy.prompt_rules(p,role)
        for rule in p.rules: assert rule['rule_id'] in prompt and rule['severity'] in prompt
    assert not checked(c,source).blocking_issues
    assert not any('media' in r['rule_id'] or 'figure' in r['rule_id'] for r in p.rules)


def test_claim_longer_than_200_and_no_media_allowed():
    c,source=teaching_case()
    conclusion='n 可以取零。'+'非负整数的范围包括零且不含负数。'*16
    assert len(conclusion)>200
    c['body_markdown']=source['source_text']=conclusion
    c['teaching_plan']['claims'][0]['conclusion']=conclusion
    c['teaching_plan']['claims'][0]['source_refs'][0]['quote']=conclusion
    source['source_obligations'][0].update(conclusion=conclusion,source_excerpt=conclusion)
    source['source_obligations'][0]['source_refs'][0]['quote']=conclusion
    assert not checked(c,source).blocking_issues
    c['figure_requests']=[]
    assert any(r['rule_id']=='CONTENT-SCHEMA' for r in checked(c,source).blocking_issues)


def test_notation_explanation_has_explicit_structure_exception():
    c,source=teaching_case()
    c['explainables']=[{'id':'N','kind':'notation','name':'记号约定','what':'记号约定','why':'固定写法',
        'markdown':'n 表示非负整数','warmup':'','steps':[], 'not_applicable_reason':'纯记号，无推导步骤'}]
    assert not checked(c,source).blocking_issues


def test_introduced_definition_in_body_does_not_require_separate_explanation_card():
    c,source=teaching_case('definition')
    source['reference_catalog']['entries']=[dict(id='C',kind='CONCEPT',label='非负整数',
        version='1',unit_id='U',markdown=c['body_markdown'])]
    c['concepts']=[dict(id='C',role='introduced',explained_where='/body_markdown')]
    assert not c['explainables']
    assert not checked(c,source).blocking_issues
    items=policy.applicable_items(c,source,policy.load_content_policy())
    assert not any('source' in row['required_evidence_kinds'] for row in items)
    assert any(row['rule_id']=='PEDAGOGY-DEFINITION' for row in items)
    assert any(row['rule_id']=='CONCEPT-EXPLANATION-FIDELITY' for row in items)


def test_omitted_binding_keeps_source_review_without_mandatory_citation():
    c,source=teaching_case()
    c['teaching_plan']['claims']=[]
    c['teaching_plan']['goals']=[]
    c['teaching_evidence']=[]
    items=policy.applicable_items(c,source,policy.load_content_policy())
    fidelity=next(row for row in items if row['rule_id']=='SOURCE-FIDELITY')
    assert fidelity['required_evidence_kinds']==[]
    assert fidelity['required'] is True


def test_required_source_obligations_and_textbook_examples_cannot_disappear():
    c,source=teaching_case()
    c['teaching_plan']['claims']=[];c['teaching_plan']['goals']=[];c['teaching_evidence']=[]
    source['source_examples']=[{'id':'E-01','label':'例1','statement':'原题条件','book_solution':'原书解答','source_line':1}]
    report=checked(c,source)
    assert any(r['rule_id']=='CONTENT-COVERAGE' for r in report.warnings)
    assert any(r['issue_key']=='changed-source-example-E-01' for r in report.blocking_issues)


@pytest.mark.parametrize('damage',['v2','v3','claim-type','step-type'])
def test_content_schema_and_claim_step_object_types_are_strict(damage):
    c,source=teaching_case()
    if damage=='v2': c['_meta']['schema_version']='2.0'
    if damage=='v3': c=candidate()
    if damage=='claim-type': c['teaching_plan']['claims']=['wrong']
    if damage=='step-type': c['explainables']=[{'id':'X','kind':'procedure','name':'步骤','markdown':'说明','steps':['wrong']}]
    assert any(r['rule_id']=='CONTENT-SCHEMA' for r in checked(c,source).blocking_issues)


def test_historical_v3_is_readable_but_cannot_get_current_policy_pass():
    c=candidate();_,source=teaching_case()
    assert parse_content(c).as_dict()==c
    assert checked(c,source).decision=='needs_repair'


def test_prompts_use_current_policy_digest_and_style_rules():
    p=policy.load_content_policy()
    assert p.digest in policy.prompt_rules(p,'author')
    for word in policy.STYLE_WORDS:
        assert word in policy.prompt_rules(p,'author')


def test_legacy_profile_uses_empty_lists_but_different_guidance_changes_identity():
    content, source = teaching_case()
    profile = source['learner_profile']
    keys = ('example_patterns', 'visual_triggers', 'media_redlines')
    for key in keys:
        assert profile.pop(key) == []
    source['source_context_hash'] = policy.SourceContext.model_validate(source).digest
    frozen = policy.load_content_policy(profile)
    assert not policy.check_content(content, source, frozen).blocking_issues
    for key in keys:
        changed = policy.load_content_policy({**profile, key: ['本学科指导']})
        assert changed.learner_profile_digest != frozen.learner_profile_digest
        report = policy.check_content(content, source, changed)
        assert any(row['issue_key'] == 'profile-mismatch' for row in report.blocking_issues)


def test_beat_length_checks_main_blocks_and_does_not_request_a_repair():
    content, source = teaching_case()
    proof, example = '证' * 810, '例' * 820
    content['body_markdown'] = '\n\n'.join(('### 第一节', '甲' * 800, proof, example, '### 第二节', '乙' * 400, '乙' * 401))
    for evidence, quote, role in zip(content['teaching_evidence'], [proof, example], ['proof', 'worked_example']):
        evidence.update(quote=quote, reader_role=role)
    report = checked(content, source)
    assert not report.blocking_issues and report.decision == 'needs_review'
    warning, = [row for row in report.warnings if row['rule_id'] == 'STYLE-BEAT-LENGTH']
    assert warning['severity'] == 'warning' and warning['json_pointer'] == '/body_markdown'
    assert warning['measured'] == 801 and warning['threshold'] == 800
    receipt = next(row for row in report.rule_results if row['rule_id'] == 'STYLE-BEAT-LENGTH')
    assert receipt['executed'] and not receipt['required'] and receipt['status'] == 'pass'
    assert not any(item['rule_id'] == 'STYLE-BEAT-LENGTH' for item in
                   policy.applicable_items(content, source, policy.load_content_policy()))


def test_beat_length_warns_when_over_1000_chars_have_no_subheadings():
    body = '\n\n'.join(['甲' * 300] * 4)
    warnings = policy.beat_length_warnings({'body_markdown': body})
    assert len(warnings) == 1
    assert warnings[0]['issue_key'] == 'missing-beat-headings'
    assert warnings[0]['measured'] == 1200 and warnings[0]['threshold'] == 1000


def test_beat_length_ignores_other_fields_formulas_and_independent_proofs():
    block = '甲' * 800
    body = '### 第一节\n' + block + '$x$\n### 下一概念\n' + block + '\n\n证明：' + block * 2 + '证毕。'
    assert not policy.beat_length_warnings({'body_markdown': body, 'summary': block * 2})


def test_source_example_boundary_handles_qed_box_without_inline_false_positives():
    from aiforstudy.blocks.content.source_context import extract_source_examples
    text = (
        '例8.5.2. 证明向量组不存在。解 矛盾！因此不存在. □'
        '例8.5.3. 给定二次型 $Q(x,y,z)$。解 由正定判据，见例8.5.2 和由例 8.5.3 可知 $\\lambda>1$。'
    )
    examples = extract_source_examples(text)
    assert [row['label'] for row in examples] == ['例8.5.2', '例8.5.3']
    assert '□' not in examples[1]['statement']
    assert '见例8.5.2' in examples[1]['book_solution']


def test_normalize_content_backfills_frozen_source_examples_by_id_and_label():
    from aiforstudy.blocks.content.json_only import normalize_content
    _, source = teaching_case()
    source['source_examples'] = [
        {'id': 'E-01', 'label': '例8.5.1', 'statement': '原题1', 'book_solution': '完整原解1', 'source_line': 10},
        {'id': 'E-02', 'label': '例8.5.2', 'statement': '原题2', 'book_solution': '完整原解2', 'source_line': 20},
    ]
    draft = {
        'body_markdown': '正文',
        'examples': [
            {'id': 'E-01', 'label': '例8.5.1', 'statement': '简写题1', 'book_solution': '',
             'approach': '思路1', 'steps': [{'id': 'S1', 'markdown': '步骤1'}], 'conclusion': '结论1'},
            {'id': 'EX-852', 'label': '例 8.5.2：正定性', 'statement': '', 'book_solution': '',
             'approach': '思路2', 'steps': [{'id': 'S2', 'markdown': '步骤2'}], 'conclusion': '结论2'},
        ],
    }
    normalized = normalize_content(draft, source)
    first, second = normalized['examples']
    assert first['kind'] == 'source' and first['statement'] == '原题1'
    assert first['book_solution'] == '完整原解1' and first['source_line'] == 10
    assert first['approach'] == '思路1' and first['conclusion'] == '结论1'
    assert second['kind'] == 'source' and second['id'] == 'EX-852'
    assert second['statement'] == '原题2' and second['book_solution'] == '完整原解2'
    assert second['source_line'] == 20 and second['approach'] == '思路2'


def test_balanced_review_criteria_lists_hard_fail_items():
    from aiforstudy.blocks.content.review import BALANCED_CRITERIA
    criteria = dict(BALANCED_CRITERIA)
    assert '行/列' in criteria['CONTENT-KNOWLEDGE'] and '虚假勘误' in criteria['CONTENT-KNOWLEDGE']
    assert '禁止降级 warning' in criteria['CONTENT-KNOWLEDGE']
    assert '缺少教学解答步骤必须判 fail' in criteria['CONTENT-STEPS']


def test_substantive_verification_and_soft_guidance_share_the_frozen_rules():
    rules = {r['rule_id']: r['requirement'] for r in policy.load_content_policy().rules}
    for rule, phrases in {
        'CONTENT-BASIS': ('为什么想到', '为什么允许', '合法性依据', '成立条件', 'fail', 'warning'),
        'CONTENT-PREREQUISITES': ('前章符号', '2–6 字', '2–3 句', '模型画面', '阅读断层'),
        'PEDAGOGY-THEOREM': ('构造动机', '极小具体例子', '一般符号', 'warning'),
        'ASSESSMENT-ALIGNMENT': ('逐选项独立验算', '无解', '多解', '解析矛盾', 'fail', '繁琐手算', 'warning'),
    }.items():
        assert all(phrase in rules[rule] for phrase in phrases)


def test_present_source_chain_must_resolve_real_text_or_grounded_claim():
    c,source=teaching_case()
    c['examples']=[{'id':'X','kind':'derived_example','statement':'教学构造','approach':'用当前约定判断',
        'conclusion':'符合约定','source_refs':[{'kind':'textbook','quote':'不存在的教材条件'}],
        'steps':[{'id':'S','markdown':'推导','basis':'条件','basis_refs':['K']}]}]
    assert any(r['issue_key'].startswith('invalid-source:') for r in checked(c,source).blocking_issues)
    c['examples'][0]['source_refs']=[{'kind':'content','claim_id':'K'}]
    assert not checked(c,source).blocking_issues
