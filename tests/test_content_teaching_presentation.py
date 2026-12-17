"""Lesson checks must return repairable locations for reader presentation errors."""
import json

import pytest

from aiforstudy.blocks.content.content_policy import check_content, load_content_policy
from aiforstudy.core.review_mode import review_override
from aiforstudy.errors import BudgetExceeded, Cancelled
from aiforstudy.pipeline import content_stages, stage_io
from aiforstudy.pipeline.services import CancelToken, Providers
from aiforstudy.providers.routing import RoleTransportRouter
from support.content_case import authoring, teaching_case
from support.prompt_context import expand_prompt_material
from test_balanced_content_review import Client as ScriptedClient
from test_content_generation_v3 import context


def test_complete_block_quote_and_omitted_quote_pass_local_checks():
    content, source = teaching_case()
    block = '取 n 为零。零满足条件。'
    content['body_markdown'] += '\n\n' + block
    content['teaching_evidence'][1].update(quote=block, reader_role='worked_example')

    report = check_content(content, source, load_content_policy())

    assert report.decision == 'needs_review'
    assert not report.blocking_issues


def test_all_bad_quotes_get_item_specific_blocking_findings_and_repair_guidance():
    content, source = teaching_case()
    content['body_markdown'] += '\n\n取 n 为零。零满足条件。\n\n重复的块。\n\n重复的块。'
    evidence = content['teaching_evidence']
    template = evidence[0]
    # Single-block partial quote now auto-snaps; cross-block partial, ambiguous, and missing still fail.
    for quote in ('零满足条件。\n\n重复的', '重复的块。', '在正文中找不到的块。'):
        evidence.append({**template, 'quote': quote})

    report = check_content(content, source, load_content_policy())

    assert report.decision == 'needs_repair'
    findings = {row['json_pointer']: row for row in report.blocking_issues}
    assert set(findings) == {'/teaching_evidence/2', '/teaching_evidence/3', '/teaching_evidence/4'}
    for row in findings.values():
        hint = row['repair_hint']
        assert all(term in hint for term in ('quote', 'Markdown', '完整', '唯一', '省略', '字段'))


@pytest.mark.parametrize(('field', 'value'), [
    ('reader_pointer', '/examples/99/statement'),
    ('reader_role', 'aside'),
])
def test_invalid_reader_field_identifies_evidence_item_and_field_to_fix(field, value):
    content, source = teaching_case()
    content['teaching_evidence'][1][field] = value

    report = check_content(content, source, load_content_policy())

    assert report.decision == 'needs_repair'
    assert any(row['json_pointer'] == '/teaching_evidence/1' and field in row['repair_hint']
               for row in report.blocking_issues)


def test_conflicting_roles_get_a_blocking_finding_on_the_evidence_list():
    content, source = teaching_case()
    block = '取 n 为零。零满足条件。'
    content['body_markdown'] += '\n\n' + block
    evidence = content['teaching_evidence']
    evidence[0]['reader_role'] = 'main'
    evidence[1].update(quote='零满足条件。', reader_role='worked_example')
    evidence.append({**evidence[1], 'quote': block, 'reader_role': 'proof'})

    report = check_content(content, source, load_content_policy())

    assert report.decision == 'needs_repair'
    assert any(row['json_pointer'] == '/teaching_evidence'
               and ('冲突' in row['problem'] or 'conflict' in row['problem'].lower())
               and 'reader_role' in row['repair_hint'] for row in report.blocking_issues)


@pytest.mark.parametrize(('review_enabled', 'fix_quote', 'quality'), [
    (True, True, 'accepted'),
    (True, False, 'rejected'),
    (False, False, 'not_checked'),
])
def test_lesson_spends_at_most_one_round_repairing_partial_quotes(
        tmp_path, monkeypatch, review_enabled, fix_quote, quality):
    content, _ = teaching_case()
    block = '取 n 为零。零满足条件。'
    content['body_markdown'] += '\n\n' + block
    content['teaching_evidence'][1]['quote'] = '本节找不到的引文。'
    content['author_note'] = '作者可携带额外 JSON 字段。'
    repair_issues, reviewed_quotes = [], []

    class Client:
        def chat_json(self, messages, **kwargs):
            request = json.loads(messages[1]['content'])
            frozen = expand_prompt_material(request['frozen_context'], request)
            if request['role_task'] == 'author':
                return {'data': authoring(content)}
            if request['role_task'] == 'repair':
                repair_issues.append(frozen['issues'])
                revised = frozen['content']
                if fix_quote:
                    revised['teaching_evidence'][1]['quote'] = block
                return {'data': authoring(revised)}
            assert request['role_task'] == 'reviewer'
            reviewed_quotes.append(frozen['candidate_content']['teaching_evidence'][1]['quote'])
            return {'data': {'blocking_issues': [], 'warnings': []}}

    client = Client()
    roles = {'lesson': client}
    if fix_quote:
        roles['text_judge'] = client
    router = RoleTransportRouter(roles)
    monkeypatch.setattr(stage_io, '_gateway_client', lambda ctx, *, role, bucket: (router.for_role(role), 'offline'))
    ctx = context(tmp_path)
    ctx.services.providers = Providers(llm=router)
    ctx.services.control.policy.content_repair_rounds_per_object = 2
    with review_override(review_enabled):
        result = content_stages.lesson_stage(ctx)

    assert result.quality_state.value == quality, result.as_dict()
    lesson = json.loads((ctx.services.store.work / 'products/lesson/U.json').read_text())['payload']
    outcome = lesson['review']['review_outcome']
    if review_enabled:
        assert outcome['rounds'] == len(repair_issues) == 1
        assert any(row['json_pointer'] == '/teaching_evidence/1' and 'quote' in row['repair_hint']
                   for row in repair_issues[0])
        if fix_quote:
            assert block in reviewed_quotes
            assert lesson['content']['teaching_evidence'][1]['quote'] == block
        else:
            assert reviewed_quotes == []
            assert any(row['json_pointer'] == '/teaching_evidence/1' for row in outcome['issues'])
    else:
        assert outcome['status'] == 'skipped'
        assert not repair_issues and not reviewed_quotes


def _draft(summary, *, bad_quote=False):
    draft, _ = teaching_case()
    draft['summary'] = summary
    if bad_quote:
        draft['teaching_evidence'][1]['quote'] = '本节正文里不存在的引文'
    return authoring(draft)


def _lesson_payload(ctx):
    path = ctx.services.store.work / 'products/lesson/U.json'
    return json.loads(path.read_text())['payload']


def _roles(client):
    return [json.loads(messages[1]['content'])['role_task'] for messages, _ in client.calls]


def _blocking(message):
    return {'blocking_issues': [{'message': message}], 'warnings': []}


def test_import_can_repair_bad_quote_with_zero_semantic_budget(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    ctx.services.control.policy.content_repair_rounds_per_object = 0
    imported = ctx.services.store.work / 'products/imported_content/U.json'
    imported.parent.mkdir(parents=True)
    imported.write_text(json.dumps(_draft('导入初稿', bad_quote=True)))
    client = ScriptedClient([_draft('引文已修正'), _blocking('尚有数学错误。')])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    with review_override(True):
        result = content_stages.lesson_stage(ctx)

    assert result.quality_state.value == 'rejected', result.as_dict()
    outcome = _lesson_payload(ctx)['review']['review_outcome']
    assert outcome['issues'] == [{'message': '尚有数学错误。'}]
    assert outcome['rounds'] == 1
    assert _roles(client) == ['repair', 'reviewer']


def test_interrupted_presentation_repair_is_charged_once_on_resume(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    client = ScriptedClient([_draft('初稿', bad_quote=True), BudgetExceeded('offline stop')])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    with review_override(True):
        with pytest.raises(BudgetExceeded, match='offline stop'):
            content_stages.lesson_stage(ctx)
        journal, = (ctx.services.store.work / 'products/content/U/authoring').glob('*/repair-*-presentation.json')
        saved = journal.read_bytes()
        assert json.loads(saved)['attempts'][0]['status'] == 'reserved'
        result = content_stages.lesson_stage(ctx)

    assert result.quality_state.value == 'rejected', result.as_dict()
    outcome = _lesson_payload(ctx)['review']['review_outcome']
    assert outcome['status'] == 'fail' and outcome['rounds'] == 1
    assert outcome['issues'][0]['json_pointer'] == '/teaching_evidence/1'
    assert journal.read_bytes() == saved
    assert _roles(client) == ['author', 'repair']


def test_cancel_during_review_stops_before_reserving_a_repair(tmp_path, monkeypatch):
    ctx = context(tmp_path)
    ctx.services.cancel = CancelToken()

    def responses():
        yield _draft('初稿')
        ctx.services.cancel.cancel('审核中取消')
        yield _blocking('漏列零。')
        yield _draft('已列出零')

    client = ScriptedClient(responses())
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    with review_override(True), pytest.raises(Cancelled, match='审核中取消'):
        content_stages.lesson_stage(ctx)

    assert _roles(client) == ['author', 'reviewer']
    assert not list((ctx.services.store.work / 'products/content/U/authoring').glob('*/repair-*.json'))


def test_local_repair_preserves_two_semantic_repairs_and_replays_all_three(tmp_path, monkeypatch):
    first_error = _blocking('漏列零。')
    last_error = _blocking('请订正判定的依据。')
    client = ScriptedClient([
        _draft('初稿', bad_quote=True), _draft('引文已修正'), first_error,
        _draft('已补充零的情形'), last_error, _draft('已订正依据'),
        {'blocking_issues': [], 'warnings': []},
    ])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    ctx = context(tmp_path)
    ctx.services.control.policy.content_repair_rounds_per_object = 2
    with review_override(True):
        for _ in range(2):
            result = content_stages.lesson_stage(ctx)
            assert result.quality_state.value == 'accepted', result.as_dict()
            lesson = _lesson_payload(ctx)
            assert lesson['content']['summary'] == '已订正依据'
            assert lesson['review']['review_outcome']['rounds'] == 3
            assert _roles(client) == ['author', 'repair', 'reviewer', 'repair', 'reviewer', 'repair', 'reviewer']

    journals = (ctx.services.store.work / 'products/content/U/authoring').glob('*/repair-*.json')
    assert sorted(path.name for path in journals) == ['repair-1-presentation.json', 'repair-2.json', 'repair-3.json']


@pytest.mark.parametrize('bad_quote_on_retry', [True, False])
def test_new_authoring_directory_inherits_each_repair_budget(tmp_path, monkeypatch, bad_quote_on_retry):
    issue = _blocking('漏列零。')
    passed = {'blocking_issues': [], 'warnings': []}
    responses = [
        _draft('初稿', bad_quote=True), _draft('引文已修正'), issue, _draft('已列出零'), passed,
        _draft('重新生成', bad_quote=bad_quote_on_retry),
    ]
    if not bad_quote_on_retry:
        responses += [issue, _draft('再次修订'), _blocking('仍有依据笔误。')]
    client = ScriptedClient(responses)
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    ctx = context(tmp_path)
    ctx.services.control.policy.content_repair_rounds_per_object = 2
    with review_override(True):
        assert content_stages.lesson_stage(ctx).quality_state.value == 'accepted'
        source = ctx.context.parse / 'source.md'
        source.write_text(source.read_text() + '\n补记：零是边界值。')
        result = content_stages.lesson_stage(ctx)

    assert result.quality_state.value == 'rejected', result.as_dict()
    outcome = _lesson_payload(ctx)['review']['review_outcome']
    assert outcome['status'] == 'fail'
    assert len(list((ctx.services.store.work / 'products/content/U/authoring').glob('*/input.json'))) == 2
    if bad_quote_on_retry:
        assert _roles(client)[5:] == ['author']
        assert outcome['rounds'] == 2
        assert outcome['issues'][0]['json_pointer'] == '/teaching_evidence/1'
    else:
        assert _roles(client)[5:] == ['author', 'reviewer', 'repair', 'reviewer']
        assert outcome['rounds'] == 3
        assert outcome['issues'] == [{'message': '仍有依据笔误。'}]


def test_semantic_repair_reintroducing_bad_quote_hits_spent_local_budget(tmp_path, monkeypatch):
    client = ScriptedClient([
        _draft('初稿', bad_quote=True), _draft('引文已修正'),
        _blocking('漏列零。'), _draft('已补充零的情形', bad_quote=True),
    ])
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    ctx = context(tmp_path)
    ctx.services.control.policy.content_repair_rounds_per_object = 2
    with review_override(True):
        result = content_stages.lesson_stage(ctx)

    assert result.quality_state.value == 'rejected', result.as_dict()
    lesson = _lesson_payload(ctx)
    assert lesson['content']['summary'] == '已补充零的情形'
    outcome = lesson['review']['review_outcome']
    assert outcome['rounds'] == 2 and outcome['status'] == 'fail'
    assert outcome['issues'][0]['json_pointer'] == '/teaching_evidence/1'
    assert _roles(client) == ['author', 'repair', 'reviewer', 'repair']


@pytest.mark.parametrize(('revised_quote', 'needs_local_repair'), [
    ('零满足条件。', False),
    ('不存在的旧引文', True),
])
def test_legacy_repair_is_rechecked_without_spending_another_round(
        tmp_path, monkeypatch, revised_quote, needs_local_repair):
    initial, _ = teaching_case()
    initial['teaching_evidence'][1]['quote'] = '本节用 n 表示非负整数，包括零。'
    fixed, _ = teaching_case()
    fixed['body_markdown'] += '\n\n零满足条件。'
    fixed['teaching_evidence'][1]['quote'] = revised_quote
    passed = {'blocking_issues': [], 'warnings': []}
    responses = [
        authoring(initial), {'blocking_issues': [{'message': '请补充零的边界情况。'}], 'warnings': []},
        authoring(fixed), passed,
    ]
    if needs_local_repair:
        corrected = authoring(fixed)
        corrected['content']['teaching_evidence'][1]['quote'] = '零满足条件。'
        responses += [corrected, passed]
    client = ScriptedClient(responses)
    monkeypatch.setattr(stage_io, '_gateway_client', lambda *args, **kwargs: (client, 'offline'))
    ctx = context(tmp_path)
    ctx.services.control.policy.content_repair_rounds_per_object = 1
    with review_override(True):
        with monkeypatch.context() as old:
            old.setattr(content_stages, 'teaching_presentation_findings', lambda *args, **kwargs: [])
            assert content_stages.lesson_stage(ctx).quality_state.value == 'accepted'
        assert len(client.calls) == 4
        result = content_stages.lesson_stage(ctx)

    assert result.quality_state.value == 'accepted', result.as_dict()
    lesson = json.loads((ctx.services.store.work / 'products/lesson/U.json').read_text())['payload']
    assert lesson['content']['body_markdown'] == fixed['body_markdown']
    assert lesson['content']['teaching_evidence'][1]['quote'] == '零满足条件。'
    assert lesson['review']['review_outcome']['rounds'] == (2 if needs_local_repair else 1)
    assert _roles(client)[4:] == (['repair', 'reviewer'] if needs_local_repair else [])


def test_lesson_cache_tracks_markdown_parser_inputs(tmp_path, monkeypatch):
    from aiforstudy.pipeline.runner import Runner
    from support.runtime_tree import copy_runtime

    package, adapters = tmp_path / 'package', tmp_path / 'adapters'
    copy_runtime(package, adapters)
    runner = object.__new__(Runner)
    monkeypatch.setattr(runner, '_runtime_package_root', lambda: package)
    monkeypatch.setattr(stage_io, '_repo_root', lambda: adapters)
    baseline = runner._stage_runtime_identity('lesson')
    stylesheet = adapters / 'blocks/render/assets/styles.css'
    stylesheet.write_bytes(stylesheet.read_bytes() + b'\n/* reader styling */\n')
    assert runner._stage_runtime_identity('lesson') == baseline

    for path in (package / 'blocks/render/layout.py',
                 package / 'blocks/render/reader_layout_probe.cjs',
                 adapters / 'blocks/render/assets/reader-markdown.js',
                 adapters / 'blocks/render/vendor/marked.min.js'):
        path.write_bytes(path.read_bytes() + b'\n')
        updated = runner._stage_runtime_identity('lesson')
        assert updated != baseline, path.name
        baseline = updated
