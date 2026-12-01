"""Model-only source compaction keeps real content, identities and exact locations."""
from copy import deepcopy
import json

import pytest

from aiforstudy.blocks.content.content_policy import load_content_policy
from aiforstudy.blocks.content.prompt import build_content_messages
from aiforstudy.blocks.content.prompt_context import compact_content_context
from aiforstudy.blocks.content.review import review_content
from aiforstudy.core.review_mode import review_override
from support.content_case import teaching_case
from support.prompt_context import expand_prompt_material as expand
from test_balanced_content_review import Client, verdicts


def rich_source():
    content, source = teaching_case()
    source['source_text'] += '\n' + ('原文必须保留的条件与完整说明。' * 30)
    source['source_text'] += '\n此处依赖相关定义。[[CONCEPT:C-RELATED|相关定义]]'
    own = '本节完整定义与条件。' * 30
    related = '实际引用定义的完整条件。' * 30
    source['reference_catalog'] = {'entries': [
        {'id': 'C-RELATED', 'kind': 'CONCEPT', 'label': '相关定义', 'version': 'v1',
         'unit_id': 'P', 'markdown': related},
        {'id': 'C-UNUSED', 'kind': 'CONCEPT', 'label': '其他定义', 'version': 'v1',
         'unit_id': 'P', 'markdown': '另一条已经通过审核的核心定义。'},
    ]}
    source['source_examples'] = [{'id': 'E1', 'label': '例1', 'statement': source['source_text'],
                                  'book_solution': own, 'source_line': 1}]
    source['source_obligations'][0].update(source_excerpt=source['source_text'],
        source_refs=[{'kind': 'textbook', 'quote': source['source_text'], 'start': 0,
                      'end': len(source['source_text']), 'unit_id': 'U', 'path': 'U.md', 'sha256': 'sha'}])
    source['source_obligations'].append({**deepcopy(source['source_obligations'][0]), 'id': 'SO-2'})
    content['body_markdown'] += ' [[CONCEPT:C-RELATED|相关定义]] 当前应用仍应核对非零条件。'
    return content, source


@pytest.mark.parametrize('mode', [True])
@pytest.mark.parametrize('role', ['author', 'reviewer', 'repair'])
def test_compact_input_retains_whole_source_candidate_ids_and_exact_evidence(mode, role):
    content, source = rich_source()
    frozen = source if role == 'author' else {'source_context': source,
        'candidate_content' if role == 'reviewer' else 'content': content,
        'available_theorem_names': ['前文定理']}
    before = deepcopy(frozen)
    with review_override(mode):
        messages = build_content_messages(role, frozen, load_content_policy())
    payload = json.loads(messages[1]['content'])
    view = payload['frozen_context'] if role == 'author' else payload['frozen_context']['source_context']
    assert frozen == before
    assert expand(view['source_text'], payload) == source['source_text']
    assert view['original_sha256'] == source['original_sha256']
    assert view['source_inputs'] == source['source_inputs']
    expanded = expand(view, payload)
    for key in ('source_examples', 'source_obligations'):
        assert expanded[key] == source[key]
    assert expanded['reference_catalog'] == source['reference_catalog']
    assert len(json.dumps(view, ensure_ascii=False)) < len(json.dumps(source, ensure_ascii=False)) * .65
    assert json.dumps(view, ensure_ascii=False).count(json.dumps(source['source_text'], ensure_ascii=False)) == 1
    if role != 'author':
        key = 'candidate_content' if role == 'reviewer' else 'content'
        assert payload['frozen_context'][key] == content
        assert payload['frozen_context']['available_theorem_names'] == ['前文定理']
    assert '不要把 $text_ref 写进正文' in payload['input_context_notes']


def test_not_exact_text_stays_literal():
    _, source = rich_source()
    source['source_text'] += '\n由定理1得到。'
    source['source_obligations'][0]['source_refs'][0]['quote'] = '勘误后的来源措辞不同，不能猜测来源位置。' * 30
    context, _ = compact_content_context(source)
    assert context['source_obligations'][0]['source_refs'][0]['quote'] == source['source_obligations'][0]['source_refs'][0]['quote']


def test_new_compact_review_journal_replays_without_an_additional_api_call(tmp_path):
    content, source = rich_source()
    client = Client(['{"blocking_issues":', {'blocking_issues': [], 'warnings': []}])
    with review_override(True):
        first = review_content(content, {}, source, (), None, client,
            correction_journal=tmp_path/'review.json', available_theorem_names=['前文定理'])
        replay = review_content(content, {}, source, (), None, client,
            correction_journal=tmp_path/'review.json', available_theorem_names=['前文定理'])
    assert len(client.calls) == 2 and replay['status'] == first['status'] == 'pass'
    initial = json.loads(client.calls[0][0][1]['content'])
    correction = json.loads(client.calls[1][0][1]['content'])
    assert 'frozen_context' in initial
    assert correction['original_response'] == '{"blocking_issues":'
    assert 'frozen_context' not in correction
    assert '前文定理' not in json.dumps(correction, ensure_ascii=False)
    assert client.calls[1][1]['syntax_repair'] is True


@pytest.mark.parametrize('text', ['正文\r\n习题\r\n末行', '正文\n习题\n', '', '无换行'])
def test_full_numbered_source_is_readable_and_exactly_reconstructs_line_endings(text):
    from aiforstudy.blocks.content.exercise_regions import numbered_source_lines
    _, source = rich_source()
    source['source_text'] = text
    with review_override(True):
        payload = json.loads(build_content_messages('author', source, load_content_policy())[1]['content'])
    lines = numbered_source_lines(text)
    assert [row['line'] for row in lines] == list(range(1, len(lines)+1))
    assert ''.join(row['text'] for row in lines).encode() == text.encode()
    assert expand(payload['frozen_context']['source_text'], payload) == text


def test_author_previous_rejection_and_output_remain_literal():
    content, source = rich_source()
    source['previous_rejection'] = {'content': content, 'reason': source['source_text'],
                                  'original_response': {'markdown': source['source_text']}}
    result, _ = compact_content_context(source)
    assert result['previous_rejection'] == source['previous_rejection']
