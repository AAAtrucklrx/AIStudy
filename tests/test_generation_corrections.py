"""Bounded correction preserves source/semantics and survives process restarts."""
from copy import deepcopy
import json

import pytest

from aiforstudy.errors import ContractError
from aiforstudy.blocks.content.content_policy import load_content_policy
from aiforstudy.blocks.content.generation import generate_content
from support.content_case import teaching_case, authoring


class SequenceClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def chat_json(self, messages, **kwargs):
        self.calls.append(deepcopy(messages))
        assert self.responses, 'unexpected extra provider call'
        value = self.responses.pop(0)
        if isinstance(value, BaseException):
            raise value
        return {'data': deepcopy(value)}


def math_case():
    content, source = teaching_case()
    content['teaching_plan']['claims'][0]['math_model_refs'] = ['M']
    content['math_models'] = [dict(schema_version='1.0', model_id='M', symbols=[], objects=[],
        conditions=[], claims=[dict(claim_id='K', kind='abstract', math_object_id='n-object',
            reason='集合约定需要逐字来源审核，不能凭一次代入证明。')], source_refs=['SO'])]
    bad = authoring(content)
    good = deepcopy(bad)
    model = good['content']['math_models'][0]
    model['symbols'] = [dict(name='n', domain='integer', assumptions=['nonnegative'])]
    model['objects'] = [dict(math_object_id='n-object', kind='scalar', expr={'op':'var','name':'n'})]
    return source, bad, good


@pytest.mark.parametrize('valid',[True,False])
def test_concrete_relation_allows_constant_operand_and_still_gets_math_verification(valid):
    from aiforstudy.blocks.content.math_checks import check_content_math
    source,_,candidate=math_case()
    model=candidate['content']['math_models'][0]
    var={'op':'var','name':'n'}
    model['objects']=[{'math_object_id':'left','kind':'scalar',
        'expr':{'op':'sub','left':var,'right':var} if valid else var},
        {'math_object_id':'zero','kind':'scalar','expr':{'op':'const','value':0}}]
    model['claims']=[{'claim_id':candidate['content']['teaching_plan']['claims'][0]['id'],
        'kind':'identity','math_object_id':'left','lhs_object_id':'left','rhs_object_id':'zero'}]
    content=generate_content(source,load_content_policy(),SequenceClient(candidate))['content']
    checks=check_content_math(content).as_dict()['checks']
    assert checks[0]['status']==('pass' if valid else 'fail')


def test_response_persisted_before_failing_sink_is_reused_on_restart(tmp_path):
    content, source = teaching_case(); journal=tmp_path/'author.json'
    def broken_sink(_): raise OSError('sink unavailable')
    with pytest.raises(OSError):
        generate_content(source, load_content_policy(), SequenceClient(authoring(content)), broken_sink, correction_journal=journal)
    client=SequenceClient()
    assert generate_content(source, load_content_policy(), client, correction_journal=journal)['content']['body_markdown'] == content['body_markdown']
    assert client.calls == []


def test_interrupted_call_keeps_reservation_and_does_not_restart_generation(tmp_path):
    _, source=teaching_case(); journal=tmp_path/'author.json'
    client=SequenceClient(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt): generate_content(source, load_content_policy(), client, correction_journal=journal)
    assert len(json.loads(journal.read_text())['attempts']) == 1
    replay=SequenceClient()
    with pytest.raises(ContractError, match='incomplete.*attempt'):
        generate_content(source, load_content_policy(), replay, correction_journal=journal)
    assert replay.calls == []


def test_author_rejection_is_persistent_and_replays_without_a_call(tmp_path):
    """R3-1：形状纠正次数耗尽后重放，不再调用模型。"""
    _, source = teaching_case(); journal = tmp_path/'author.json'; saved = []
    bad = {'content': {'body_markdown': ''}}
    client = SequenceClient(bad, bad, bad)
    with pytest.raises(ContractError, match='逐条修正'):
        generate_content(source, load_content_policy(), client, saved.append, correction_journal=journal, max_corrections=0)
    assert saved == [bad] * 3 and len(client.calls) == 3
    replay = SequenceClient()
    with pytest.raises(ContractError, match='逐条修正'):
        generate_content(source, load_content_policy(), replay, correction_journal=journal, max_corrections=0)
    assert replay.calls == []


@pytest.mark.parametrize('corrupt', ['input', 'response'])
def test_journal_changed_input_or_response_cannot_reset_budget(tmp_path, corrupt):
    content, source = teaching_case(); journal = tmp_path/'author.json'
    generate_content(source, load_content_policy(), SequenceClient(authoring(content)), correction_journal=journal)
    state = json.loads(journal.read_text())
    if corrupt == 'input': state['input_hash'] = 'different'
    else: state['attempts'][0]['response']['content']['body_markdown'] = 'different'
    journal.write_text(json.dumps(state))
    replay = SequenceClient()
    with pytest.raises(ContractError, match='frozen input|hash mismatch'):
        generate_content(source, load_content_policy(), replay, correction_journal=journal)
    assert replay.calls == []


# --------------------------------------------------------------------------- #
# D16-1 补口：语法坏掉的 JSON 是**可纠正错误**，不是传输失败
# --------------------------------------------------------------------------- #
class _RawProtocolClient:
    """按次序交回"完整但语法坏掉"的答复；模拟网关 `protocol_errors=True` 的返回。"""

    def __init__(self, *texts):
        self.texts = list(texts)
        self.calls = []

    def chat_json(self, messages, *, tag='', protocol_errors=False, **kwargs):
        from aiforstudy.providers.gateway import UNPARSED_PROTOCOL
        self.calls.append((tag, protocol_errors))
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        if text == 'VALID':
            return {'data': {'ok': True}}
        return {UNPARSED_PROTOCOL: (text, "bad-json: Expecting ',' delimiter: line 1 column 9 (char 8)")}


def _syntax_validator(raw):
    from aiforstudy.blocks.content.generation_corrections import LocalCorrectionRequired
    if isinstance(raw, dict) and raw.get('ok'):
        return raw
    raise LocalCorrectionRequired('需要修正', errors=[{'path': '/', 'code': 'schema',
        'fix': 'x', 'passing_criterion': 'y'}], allowed_paths=['/'])


MESSAGES = [{'role': 'system', 'content': 's'}, {'role': 'user', 'content': '{}'}]
BAD_JSON = '{"content": {"a": 1 "b": 2}}'


def test_bad_json_is_a_correctable_error_not_a_fatal_model_call(tmp_path):
    """漏逗号 → 拿回原文当可纠正错误、并**真的**再要一轮；不是重发到判死整节。

    实测来源：run-20261011-192312-e78388 的 SS02 —— 模型三份答复都少一个逗号，
    旧行为是"网关重发同一请求两次 → ModelCallFailed → 整节 blocked"。
    """
    from aiforstudy.blocks.content.generation_corrections import run_local_generation
    # Syntax has its own five-correction allowance, even when field repair is 0.
    journal = tmp_path/'syntax.json'
    client = _RawProtocolClient(BAD_JSON)
    with pytest.raises(ContractError, match='逐条修正'):
        run_local_generation(MESSAGES, client, _syntax_validator, tag='content-repair:U',
                             correction_tag='content-repair-correction:U', correction_journal=journal)
    assert [tag for tag, _ in client.calls] == ['content-repair:U'] + ['content-repair-correction:U'] * 5
    assert all(flag for _, flag in client.calls), '交付物协议调用必须声明 protocol_errors=True'
    feedback = json.loads(journal.read_text())['merged_feedback']
    assert feedback['errors'][0]['code'] == 'json_syntax'
    # 合法答复一次通过
    out = run_local_generation(MESSAGES, _RawProtocolClient('VALID'), _syntax_validator,
                               tag='content-repair:U', correction_tag='content-repair-correction:U')
    assert out == {'ok': True}


def test_bad_json_feedback_carries_decoder_position_and_context_only(tmp_path):
    """纠正请求要带**精确解码位置与片段**，且语法轮不下发 preserve 清单（它根本不是 JSON）。"""
    from aiforstudy.blocks.content.generation_corrections import run_local_generation
    client = _RawProtocolClient(BAD_JSON)
    journal = tmp_path/'syntax.json'
    with pytest.raises(ContractError, match='逐条修正'):
        run_local_generation(MESSAGES, client, _syntax_validator,
                             tag='content-repair:U', correction_tag='content-repair-correction:U',
                             correction_journal=journal)
    feedback = json.loads(journal.read_text())['merged_feedback']
    error = feedback['errors'][0]
    assert error['code'] == 'json_syntax'
    # 位置取自 Python 自己的解码器，不写死常量：报的就是这一份原文的真实坏点。
    with pytest.raises(json.JSONDecodeError) as caught:
        json.loads(BAD_JSON)
    assert error['position']['char'] == caught.value.pos
    assert '⟪错误位置⟫' in error['context']
    assert error['context'].startswith('{') and error['context'].rstrip().endswith('}')
    assert error['passing_criterion']
    assert feedback['original_response'] == BAD_JSON
    # 完整返回 JSON 不再授意从头重写；错误行与外层指令都须保留无关内容。
    for instruction in (feedback['instruction'], error['fix']):
        assert '整份重写' not in instruction and '完整重写' not in instruction
        assert '语法' in instruction and '完整' in instruction
        assert '保留' in instruction or '保持原样' in instruction
    assert 'preserve' not in feedback, '语法坏掉时没有可比结构，preserve 清单不该下发'


def test_persistent_bad_json_stops_after_five_syntax_corrections():
    """连交坏 JSON 时，1 原始 + 5 语法纠正后停止，不无限重发。"""
    from aiforstudy.blocks.content.generation_corrections import run_local_generation
    client = _RawProtocolClient(BAD_JSON)
    with pytest.raises(ContractError, match='逐条修正'):
        run_local_generation(MESSAGES, client, _syntax_validator,
                             tag='content-repair:U', correction_tag='content-repair-correction:U')
    assert [tag for tag, _ in client.calls] == ['content-repair:U'] + ['content-repair-correction:U'] * 5
