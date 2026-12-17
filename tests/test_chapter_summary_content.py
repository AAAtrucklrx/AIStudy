import json

import pytest

from aiforstudy.blocks.content.chapter_summary import generate_summary, review_summary
from aiforstudy.core import prompt_assets
from aiforstudy.core.digest import digest_text
from aiforstudy.core.review_mode import review_override
from aiforstudy.errors import ContractError


LESSONS = [
    {'unit_id': 'U1', 'title': '消元', 'body_markdown': '比较增广矩阵和系数矩阵的秩。',
     'original_text': '原书副本', 'examples': [{'approach': '先做行变换。'}]},
    {'unit_id': 'U2', 'title': '齐次方程组', 'body_markdown': '讨论非零解。',
     'explainables': [{'what': '秩小于未知数个数时存在非零解。'}]},
]
SUMMARY = {
    'chapter_id': 'CH08', 'title': '线性方程组',
    'symbol_table': [{'symbol': '$A$', 'meaning': '系数矩阵', 'scope': '本章'}],
    'items': [{'topic': '齐次方程组非零解判定', 'when_to_use': '齐次方程组有无非零解？', 'core_intuition': '看有没有自由变量。',
               'first_step': '把 $A$ 行化简。', 'pitfalls': '零解总存在，不能据此断定有非零解。'}],
}


class Client:
    def __init__(self, *answers):
        self.calls = []
        self.answers = iter(answers)

    def chat_json(self, messages, **kwargs):
        self.calls.append(messages)
        return {'data': next(self.answers)}


def test_chapter_author_and_judge_use_same_ordered_evidence(tmp_path):
    client = Client(SUMMARY, {'blocking_issues': [{'message': '记号与第二节冲突。'}], 'warnings': []})
    summary = generate_summary('CH08', LESSONS, client, journal=tmp_path/'author.json')
    assert summary == {**SUMMARY, 'cross_section_map': ''}
    with review_override(False):
        assert review_summary(summary, LESSONS, client, journal=None)['status'] == 'skipped'
    with review_override(True):
        assert review_summary(summary, LESSONS, client, journal=tmp_path/'judge.json')['status'] == 'fail'
    author, judge = client.calls
    asset = prompt_assets.load_prompt_asset('content/chapter_summary.md')
    assert author[0]['content'] == judge[0]['content'] == asset.text
    request, check = (json.loads(call[1]['content']) for call in client.calls)
    assert check['candidate_summary'] == summary
    inputs = request['lessons']
    assert inputs == check['lessons']
    assert [row['body_markdown'] for row in inputs] == [row['body_markdown'] for row in LESSONS]
    assert inputs[0]['examples'] == LESSONS[0]['examples'] and 'original_text' not in inputs[0]
    assert inputs[1]['explainables'] == LESSONS[1]['explainables']


def test_summary_uses_bounded_protocol_correction_and_replays_exact_input(tmp_path):
    journal = tmp_path/'summary.json'
    client = Client({**SUMMARY, 'items': [{}]}, {**SUMMARY, 'chapter_id': 'CH09'}, SUMMARY)
    for _ in range(2):
        result = generate_summary('CH08', LESSONS, client, journal=journal, input_hash='frozen')
        assert result['items'] == SUMMARY['items']
    assert len(client.calls) == 3
    with pytest.raises(ContractError, match='frozen input'):
        generate_summary('CH08', LESSONS, client, journal=journal, input_hash='changed')


def test_invalid_summary_does_not_reset_attempts_on_resume(tmp_path):
    client = Client(*([{'items': []}] * 3))
    for _ in range(2):
        with pytest.raises(ContractError):
            generate_summary('CH08', LESSONS, client, journal=tmp_path/'summary.json')
    assert len(client.calls) == 3


def test_prompt_edit_invalidates_summary_journal(tmp_path, monkeypatch):
    journal = tmp_path/'summary.json'
    client = Client(SUMMARY)
    generate_summary('CH08', LESSONS, client, journal=journal)
    asset = prompt_assets.load_prompt_asset('content/chapter_summary.md')
    changed = asset.text + ' '
    monkeypatch.setattr(prompt_assets, 'load_prompt_asset',
                        lambda name: prompt_assets.PromptAsset(name, changed, digest_text(changed)))
    with pytest.raises(ContractError, match='frozen input'):
        generate_summary('CH08', LESSONS, client, journal=journal)
