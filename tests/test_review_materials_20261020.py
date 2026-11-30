"""正文提示词和审核材料的边界。"""
import json

from aiforstudy.blocks.content.content_policy import load_content_policy
from aiforstudy.blocks.content.json_only import normalize_author_output
from aiforstudy.blocks.content.prompt import build_content_messages
from aiforstudy.core.review_mode import review_override
from support.content_case import teaching_case

def test_prompts_review_registered_definitions_and_repair_the_current_summary():
    _, source = teaching_case()
    policy = load_content_policy()
    with review_override(True):
        author = build_content_messages('author', source, policy)[0]['content']
        repair = build_content_messages('repair', {'source_context': source}, policy)[0]['content']
    assert '"role":"introduced"' in author and 'summary 随正文一起审核' in author
    assert '同步修正本节 content.concepts 中对应的 summary' in repair


def test_ticket_responses_survive_normalization_but_not_the_reader():
    from aiforstudy.blocks.content.reader_document import project_reader
    responses = [{'ticket_id': 'T1', 'decision': 'kept', 'basis': '反例：a=0 时条件仍成立。'}]
    env = normalize_author_output({'content': {'body_markdown': '正文'}, 'ticket_responses': responses})
    assert env['content']['ticket_responses'] == responses
    content, _ = teaching_case()
    content['ticket_responses'] = responses
    with review_override(True):
        reader = project_reader(normalize_author_output({'content': content})['content'], {'entries': []}).as_dict()
    assert '反例' not in json.dumps(reader, ensure_ascii=False)
