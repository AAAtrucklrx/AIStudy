"""The actual production messages carry an executable presentation protocol."""
import json
import pytest
from aiforstudy.blocks.content.content_contracts import LessonContentV4
from aiforstudy.blocks.content.reader_document import project_reader
from aiforstudy.blocks.content.teaching_projection import compile_teaching_presentation
from aiforstudy.blocks.content.content_policy import load_content_policy
from aiforstudy.blocks.content.prompt import build_content_messages
from aiforstudy.core.review_mode import review_override
from support.content_case import reference_catalog, teaching_case


@pytest.fixture(params=[True, False], ids=['review-on', 'review-off'])
def review_mode(request):
    with review_override(request.param):
        yield


@pytest.fixture(params=['author', 'repair', 'reviewer'])
def messages(request, review_mode):
    _, source = teaching_case()
    return build_content_messages(request.param, source, load_content_policy())


def test_system_prompt_explains_evidence_and_display_roles(messages):
    system = messages[0]['content'].replace('`', '')
    for term in (
        'teaching_evidence', 'goal_id', 'claim_refs', 'reader_pointer',
        '省略 quote', '选中整个字段', '唯一匹配', '自动吸附该完整块',
        'reader_role 省略或填 "main" 表示主线', '可折叠的正式证明用 "proof"',
        '完整例题用 "worked_example"', '同一块的显式角色必须一致',
        '必要条件', '可迁移', '正式证明可选',
    ):
        assert term in system


def test_delivered_example_compiles_with_main_claim_coverage(messages):
    payload = json.loads(messages[1]['content'])
    example = LessonContentV4.model_validate(payload['reader_presentation_example'])
    goals = {g.id for g in example.teaching_plan.goals}
    claims = {c.id for c in example.teaching_plan.claims}
    assert {e.reader_role for e in example.teaching_evidence} == {'main', 'proof', 'worked_example'}
    for evidence in example.teaching_evidence:
        assert evidence.goal_id in goals
        assert evidence.claim_refs and set(evidence.claim_refs) <= claims
        assert evidence.reader_pointer == '/body_markdown'
        assert evidence.quote and evidence.quote in example.body_markdown
        assert example.body_markdown.count(evidence.quote) == 1
    reader = project_reader(example, reference_catalog())
    projection = compile_teaching_presentation(example, reader)
    assert set(projection['roles'].values()) == {'main', 'proof', 'worked_example'}
    assert projection['claim_main_blocks']['K-CONVENTION']
    # Existing drafts must not silently become explicit-main protections.
    raw = example.model_dump(mode='json', by_alias=True)
    for evidence in raw['teaching_evidence']:
        evidence.pop('reader_role', None)
    legacy = LessonContentV4.model_validate(raw)
    assert all(e.reader_role is None for e in legacy.teaching_evidence)
