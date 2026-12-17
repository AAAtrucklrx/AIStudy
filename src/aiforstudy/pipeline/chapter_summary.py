"""Generate one recap from the verified lesson receipts of a complete chapter."""
import json
import re

from ..blocks.content.chapter_summary import ChapterSummaryV1, generate_summary, review_summary
from ..blocks.content.content_contracts import content_digest
from ..blocks.content.generation_corrections import run_local_generation, shape_error
from ..contracts.enums import QualityState
from ..contracts.review import REVIEW_PASSED
from ..contracts.stage import StageResult
from ..core.digest import digest_file, digest_of
from ..core.jsonio import read_json
from ..core.prompt_assets import load_prompt_asset
from ..core.review_mode import review_enabled, unreviewed
from ..errors import CapabilityError, ConfigError, ContractError
from .gateway_client import model_role_identity
from .services import reraise_control_error
from .stage_io import _emit, _gateway_client, _store_root


def _product(ctx, state):
    """Never fall back to an old product left by a failed attempt."""
    if not state.finished_ok() or (review_enabled() and state.quality_state is not QualityState.ACCEPTED):
        raise ContractError(f'{state.node_id} 未完成或尚未通过审核')
    path = _store_root(ctx) / 'products' / state.stage / f'{state.scope_key}.json'
    ctx.services.store.require_local_output(path)
    recorded = next((row['content_digest'] for row in state.outputs if row['path'] == str(path)), None)
    if not recorded or digest_file(path) != recorded:
        raise ContractError(f'{state.node_id} 产物哈希不匹配')
    return read_json(path)['payload'], recorded


def _client(ctx, role, bucket):
    client, _ = _gateway_client(ctx, role=role, bucket=bucket)
    if client is None:
        raise CapabilityError(f'章小结缺少 {role} 模型连接')
    client.scope_kind = 'chapter'
    return client


def _repair(ctx, summary, review, lessons, journal, key):
    """A rejected draft can get one targeted revision on explicit resume."""
    chapter = ctx.node.scope_key
    request = {'role_task': 'chapter_summary', 'chapter_id': chapter, 'input_hash': key,
               'instruction': '以原稿为底稿，对照各节逐项修复审核指出的问题，保留无误内容。返回完整小结。',
               'previous_summary': summary, 'feedback': review,
               'lessons': [{k: row[k] for k in ('unit_id', 'title', 'body_markdown', 'explainables')}
                           for row in lessons]}
    messages = [{'role': 'system', 'content': load_prompt_asset('content/chapter_summary.md').text},
                {'role': 'user', 'content': json.dumps(request, ensure_ascii=False)}]

    def validate(raw):
        try:
            result = ChapterSummaryV1.model_validate(raw)
            if result.chapter_id != chapter:
                raise ValueError('小结章号不符')
            return result.model_dump(mode='json')
        except ValueError as exc:
            raise shape_error(str(exc), code='chapter_summary_shape', fix='修复小结字段，保持章号。',
                              passing_criterion='返回完整章小结对象。') from exc

    return run_local_generation(messages, _client(ctx, 'lesson', 'chapter'), validate,
        tag=f'chapter-summary-repair:{chapter}', correction_tag=f'chapter-summary-repair-correction:{chapter}',
        correction_journal=journal, max_corrections=2)


def chapter_summary_stage(ctx):
    chapter = ctx.node.scope_key
    stage = ctx.node.stage
    enabled = review_enabled()
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', chapter):
            raise ContractError('章标识格式无效')
        states = ctx.services.store.node_states()
        lessons, sources = [], []
        for dep in ctx.node.requires:
            row, sha = _product(ctx, states[dep])
            content, audit = row['content'], row['review']
            if (content['book_id'] != ctx.context.book_id or content['unit_id'] != states[dep].scope_key
                    or row['content_hash'] != content_digest(content)
                    or audit['content_hash'] != row['content_hash']
                    or (enabled and audit['review_outcome']['status'] not in REVIEW_PASSED)):
                raise ContractError(f'{dep} 正文身份或审核证据不符')
            lessons.append(content)
            sources.append({'unit_id': content['unit_id'], 'sha256': sha, 'policy': row['policy_digest']})
        inputs = {'chapter_id': chapter, 'lessons': sources, 'review_enabled': enabled,
                  'prompt': load_prompt_asset('content/chapter_summary.md').sha256,
                  'author': model_role_identity(ctx, 'lesson')}
        key = digest_of(inputs)
        base = _store_root(ctx) / 'products' / stage
        journal = base / chapter / key[7:]
        summary = generate_summary(chapter, lessons, _client(ctx, 'lesson', 'chapter'),
                                   journal=journal / 'author.json', input_hash=key)
    except Exception as exc:
        reraise_control_error(exc)
        return StageResult.blocked(stage, f'章小结未生成：{exc}')

    review, findings = unreviewed(), []
    rounds = 0
    if enabled:
        try:
            inputs['judge'] = model_role_identity(ctx, 'text_judge')
            previous = states.get(ctx.node.node_id)
            retry = previous and previous.quality_state is QualityState.REJECTED
            limit = ctx.services.control.policy.content_repair_rounds_per_object
            # Replay paid drafts and verdicts. A resume can reserve at most one new revision.
            while True:
                review_key = digest_of([inputs, summary])
                review = review_summary(summary, lessons, _client(ctx, 'text_judge', 'text_audit'),
                                        journal=journal / f'review-{review_key[7:]}.json', input_hash=review_key)
                if review['status'] != 'fail':
                    break
                path = journal / f'repair-{rounds + 1}-{review_key[7:]}.json'
                if not path.exists():
                    if not retry or len(list((base / chapter).glob('*/repair-*.json'))) >= limit:
                        break
                    retry = False
                summary = _repair(ctx, summary, review, lessons, path, review_key)
                rounds += 1
                review = unreviewed()
        except Exception as exc:
            reraise_control_error(exc)
            findings.append({'code': 'REVIEW_INCOMPLETE', 'why': f'章小结返修或审核未完成：{exc}'})
        review['rounds'] = rounds
        findings.extend([*review['issues'], *review['warnings']])
    ref = _emit(ctx, name=stage, kind='chapter.summary', file_type='ChapterSummaryV1',
                path=base / f'{chapter}.json', inputs=inputs, findings=findings,
                payload={'summary': summary, 'lessons': sources,
                         'review_enabled': enabled, 'review_outcome': review})
    quality = QualityState.NOT_CHECKED
    if enabled:
        quality = (QualityState.ACCEPTED if review['status'] in REVIEW_PASSED else
                   QualityState.REJECTED if review['status'] == 'fail' else QualityState.NEEDS_REVIEW)
    return StageResult.ok(stage, outputs=(ref,), quality_state=quality, findings=findings)


def summaries_for_build(ctx):
    states = ctx.services.store.node_states()
    summaries = {}
    for dep in ctx.node.requires:
        if not dep.startswith('chapter_summary:'):
            continue
        chapter = states[dep].scope_key
        try:
            row, _ = _product(ctx, states[dep])
            if (row['summary']['chapter_id'] == chapter and
                    (not review_enabled() or row['review_outcome']['status'] in REVIEW_PASSED)):
                summaries[chapter] = row['summary']
        except (ContractError, ConfigError, KeyError, OSError) as exc:
            ctx.log(f'{chapter} 小结不参与本次预览：{exc}')
    return summaries
