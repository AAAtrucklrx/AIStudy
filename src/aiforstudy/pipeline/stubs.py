"""Offline fixtures for the same graph and reader used by production."""
from pathlib import Path

from ..contracts.stage import StageResult
from ..core.digest import digest_of
from ..core.jsonio import read_json, write_json_atomic
from ..core.review_mode import unreviewed
from .graph import GRAPH_VERSION
from .services import StageRegistry
from .stage_io import _emit

SYNTHETIC_PREFIX = 'synthetic.'


def _synthetic(ctx, payload, *, key=None):
    stage = ctx.node.stage
    path = ctx.services.store.work / 'products' / stage / f'{key or stage}.json'
    ref = _emit(ctx, name=stage, kind=SYNTHETIC_PREFIX + stage, file_type=SYNTHETIC_PREFIX + stage,
                payload=payload, inputs={'scope': ctx.node.scope_key}, path=path)
    return StageResult.ok(stage, outputs=(ref,))


def _parse(ctx):
    ctx.services.cancel.checkpoint()
    return _synthetic(ctx, {'source': 'offline smoke fixture'})


def _prepare(ctx):
    from .planner import read_catalog
    from .preparation import _mutable

    ctx.services.cancel.checkpoint()
    parse = ctx.context.parse
    files = ()
    if read_catalog(parse) is None:
        parse = _mutable(ctx)
        catalog = parse / 'chapters.json'
        write_json_atomic(catalog, {
            'chapters': [{'id': 'CH01', 'title': '离线流程测试'}],
            'lesson_units': [{'unit_id': 'CH01-S01', 'level': 'section',
                              'chapter': 'CH01', 'title': '合成测试单元'}],
        })
        files = (str(catalog),)
    result = _synthetic(ctx, {'source_materials': {'source_dir': str(parse.resolve())}})
    result.input_files = files
    return result


def _lesson(ctx):
    from ..blocks.content.json_only import normalize_content

    unit = ctx.node.scope_key
    content = normalize_content({'book_id': ctx.context.book_id, 'unit_id': unit,
        'title': f'{unit} 合成测试单元',
        'body_markdown': '本页用于离线流程测试。这里的正文由本地替身生成。'})
    ch = digest_of(content)
    return _synthetic(ctx, {'content': content, 'content_hash': ch,
        'review': {'content_hash': ch, 'review_outcome': unreviewed()}}, key=unit)


def _chapter_summary(ctx):
    chapter = ctx.node.scope_key
    summary = {'chapter_id': chapter, 'title': '离线合成测试', 'symbol_table': [],
               'items': [{'topic': '章节展示核对', 'when_to_use': '检查章节展示', 'core_intuition': '这是合成测试内容',
                          'first_step': '对照目录', 'pitfalls': '未做教材实质审核'}]}
    return _synthetic(ctx, {'summary': summary, 'review_outcome': unreviewed()}, key=chapter)


def _media(ctx):
    unit = ctx.node.scope_key
    lesson = read_json(ctx.services.store.work / 'products/lesson' / f'{unit}.json')['payload']
    ch = lesson['content_hash']
    requirements = {'content_hash': ch, 'requests': [], 'decisions': []}
    return _synthetic(ctx, {'content_hash': ch, 'requirements': requirements,
        'requirements_hash': digest_of(requirements), 'requests': []}, key=unit)


def _interaction(ctx):
    unit = ctx.node.scope_key
    if unit in ctx.services.providers.not_applicable_scopes:
        return StageResult.not_applicable('interaction', policy='离线合成用例',
                                          evidence='该测试单元未声明交互')
    return _synthetic(ctx, {'models': [], 'results': []}, key=unit)


def _unit_stage(impl):
    def run(ctx):
        ctx.services.cancel.checkpoint()
        if ctx.node.scope_key in ctx.services.providers.fail_scopes:
            return StageResult.failed(ctx.node.stage, f'合成失败（{ctx.node.scope_key}）')
        return impl(ctx)
    return run


def smoke_registry():
    from .delivery_stage import build_stage

    registry = StageRegistry({'parse': _parse, 'prepare': _prepare, 'lesson': _unit_stage(_lesson),
        'chapter_summary': _chapter_summary,
        'media': _unit_stage(_media), 'interaction': _unit_stage(_interaction), 'build': build_stage})
    registry.graph_version = GRAPH_VERSION
    return registry


def replay_registry(cache_dir: Path | None):
    """Replay uses the production graph with a cache-only Gateway."""
    from .registry import release_registry
    return release_registry()
