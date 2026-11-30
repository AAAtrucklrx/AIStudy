"""Balanced review inspects a complete unit without reinstating representation gates."""
from copy import deepcopy
import json

import pytest

from aiforstudy.core.review_mode import review_override
from aiforstudy.blocks.content.review import review_content
from support.content_case import teaching_case


IDS = ('CONTENT-KNOWLEDGE', 'CONTENT-STEPS', 'CONTENT-SELF-CHECKS')


def verdicts(status='pass'):
    return {'verdicts': [{'criterion_id': key, 'version': 1, 'status': status,
                         'reason': '正文定义与条件正确；本节无额外推导或自测要求。',
                         'evidence_refs': []} for key in IDS]}


class Client:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = []

    def chat_json(self, messages, **kwargs):
        self.calls.append((deepcopy(messages), kwargs))
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else {'data': deepcopy(answer)}


def review(client, **kwargs):
    content, source = teaching_case()
    content.update(teaching_plan={'claims': [{'id': 'broken', 'source_refs': []}]},
                   math_models=[{'unmodeled': True}])
    with review_override(True):
        return review_content(content, {}, source, (), None, client, **kwargs).as_dict()


def test_one_complete_unit_request_allows_extra_response_fields():
    answer = {'blocking_issues': [], 'warnings': [], 'optional': 'ignored'}
    client = Client([answer])
    assert review(client) == {'status': 'pass', 'issues': [], 'warnings': [], 'rounds': 0}
    assert len(client.calls) == 1
    request = json.loads(client.calls[0][0][1]['content'])['frozen_context']
    assert len(request['criteria']) == 3
    assert request['candidate_content']['body_markdown'] == teaching_case()[0]['body_markdown']


def test_format_correction_is_durable_and_does_not_touch_body(tmp_path):
    client = Client([{'blocking_issues': False, 'warnings': []}, {'blocking_issues': [], 'warnings': []}])
    journal = tmp_path / 'review.json'
    assert review(client, correction_journal=journal)['status'] == 'pass'
    assert review(client, correction_journal=journal)['status'] == 'pass'
    assert len(client.calls) == 2
    correction = json.loads(client.calls[1][0][-1]['content'])
    assert correction['errors'][0]['path'] == '/blocking_issues'


def test_transport_failure_remains_actual_error():
    with pytest.raises(RuntimeError, match='provider outage 503'):
        review(Client([RuntimeError('provider outage 503')]))


@pytest.mark.parametrize(('answer', 'status'), [
    ({'blocking_issues': [], 'warnings': []}, 'pass'),
    ({'blocking_issues': [], 'warnings': [{'message': '可以换一个类比。'}]}, 'warn'),
    ({'blocking_issues': [{'message': '公式漏了负号。'}], 'warnings': []}, 'fail'),
])
def test_content_review_severity_comes_from_issue_lists(answer, status):
    report = review(Client([answer]))
    assert report['status'] == status
    assert report['issues'] == answer['blocking_issues']
    assert report['warnings'] == answer['warnings']


def test_format_correction_cannot_discard_an_already_read_blocking_issue():
    blocking = [{'message': '这一步把必要条件漏掉了。'}]
    client = Client([{'blocking_issues': blocking, 'warnings': False},
                     {'blocking_issues': [], 'warnings': []}])
    report = review(client)
    assert report['status'] == 'fail'
    assert report['issues'] == blocking
    assert len(client.calls) == 2
