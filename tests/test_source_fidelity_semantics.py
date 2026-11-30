from copy import deepcopy
import pytest

from aiforstudy.blocks.content.content_contracts import parse_content
from aiforstudy.blocks.content.content_policy import check_content, load_content_policy, applicable_items
from aiforstudy.blocks.content.review import build_evidence_catalog, validate_verdicts
from aiforstudy.blocks.content.review_document import build_review_document
from test_teaching_policy_v2 import teaching_case


def case():
    c, s = teaching_case()
    c['teaching_plan']['claims'][0]['conditions'] = ['n 是大于或等于零的整数']
    c['teaching_plan']['claims'][0]['conclusion'] = '本约定允许 n 等于 0。'
    c = parse_content(c).as_dict()
    p = load_content_policy(s['learner_profile'])
    return c, s, p


def test_equivalent_wording_is_not_a_proven_local_error_but_requires_fidelity_review():
    c, s, p = case()
    local = check_content(c, s, p)
    assert not [r for r in local.blocking_issues if r['issue_key'].startswith('changed-obligation')]
    item = next(r for r in applicable_items(c, s, p) if r['rule_id'] == 'SOURCE-FIDELITY')
    assert item['required'] and item['required_evidence_kinds'] == []
    doc = build_review_document(c, s['reference_catalog'])
    catalog = build_evidence_catalog(c, doc, s)
    unknown = dict(criterion_id=item['criterion_id'], version=item['version'], status='unknown',
                   reason='还未对照判断是否等价。', evidence_refs=[])
    report = validate_verdicts([item], {'verdicts':[unknown]}, catalog)
    assert report['decision'] != 'accepted'


@pytest.mark.parametrize('field,value', [('conditions', []), ('conditions', [' ']), ('conclusion', ' ')])
def test_missing_canonical_fields_are_still_local_errors(field, value):
    c, s, p = case(); c['teaching_plan']['claims'][0][field] = value
    assert any(r['issue_key'].startswith('changed-obligation') for r in check_content(c,s,p).blocking_issues)
