"""Test inputs for the standalone criterion evidence validator."""
from aiforstudy.blocks.content.content_policy import applicable_items, load_content_policy
from aiforstudy.blocks.content.reader_document import project_reader
from aiforstudy.blocks.content.review import build_evidence_catalog
from test_teaching_policy_v2 import teaching_case


def review_case():
    c, source = teaching_case()
    policy = load_content_policy(source['learner_profile'])
    doc = project_reader(c, source['reference_catalog'])
    catalog = build_evidence_catalog(c, doc, source)
    criterion = next(row for row in applicable_items(c, source, policy) if row['rule_id'] == 'SOURCE-FIDELITY')
    refs = []
    for kind in criterion['required_evidence_kinds'] or ['reader']:
        eid, entry = next((eid, entry) for eid, entry in catalog.items()
                          if entry['kind'] == kind and criterion['subject_id'] in entry['subject_ids'])
        refs.append({'evidence_id':eid,'quote':entry['text']})
    verdict = {'criterion_id':criterion['criterion_id'],'version':criterion['version'],'status':'fail',
        'reason':'读者需要明确零属于非负整数；保留该条件。','evidence_refs':refs,
        'repair_instructions':{'action':'明确包含零'}}
    return c, source, policy, criterion, catalog, verdict
