"""Render chapter and book readers, then check and package the selected scope."""
from pathlib import Path
import re
import shutil

from ..blocks.content.review_outcome import aggregate_outcomes, outcome
from ..contracts.artifact import ArtifactRef
from ..contracts.enums import QualityState
from ..contracts.review import REVIEW_PASSED
from ..contracts.stage import StageResult
from ..core.digest import digest_file, digest_of
from ..core.jsonio import read_json, write_json_atomic
from ..core.review_mode import review_enabled, unreviewed
from ..errors import ContractError
from .services import reraise_control_error
from .stage_io import _emit, _store_root


def reader_dependency_problems(export_dir):
    """修改计划 F2：页面数据用到的播放器依赖必须随入口一起交付（依赖闭包）。

    Animations need assets/animations.js (loaded on demand by app.js); canvas
    models need the MathBox runtime (loaded on demand by models.js).
    """
    import json
    export_dir=Path(export_dir)
    data_path=export_dir/'data'/'data.js'
    if not data_path.is_file():
        return ['缺页面数据 data/data.js']
    text=data_path.read_text(encoding='utf-8')
    try:
        data=json.loads(text[text.index('=')+1:].strip().rstrip(';'))
    except (ValueError, IndexError) as exc:
        return [f'页面数据无法解析：{exc}']
    problems=[]
    if any(data.get('animations') or {}) and not (export_dir/'assets'/'animations.js').is_file():
        problems.append('页面数据含动画，但缺 assets/animations.js（播放器脚本）')
    canvas=any(isinstance(m,dict) and m.get('kind')=='canvas' for m in (data.get('models') or {}).values())
    if canvas:
        for name in ('mathbox.min.js','three.min.js'):
            if not (export_dir/'assets'/'mathbox'/name).is_file():
                problems.append(f'页面数据含画布模型，但缺 assets/mathbox/{name}')
    return problems


def _render_reader_projection(ctx, *, key, units, chapter_units, chapter_summaries=None):
    """Export one current reader scope; chapters and the book use identical code."""
    ctx.services.cancel.checkpoint()
    ctx.services.control.check()
    from ..blocks.render.diagnostics import build_reader_snapshot, annotate_reader_check
    from ..checks.offline import check_browser_execution
    check_page=review_enabled()
    run=_store_root(ctx).parent
    snapshot=build_reader_snapshot(run,unit_ids=list(units),out_dir=_store_root(ctx)/'reader-snapshots'/key,
        parse_root=Path(ctx.context.parse),require_complete_units=True,
        chapter_summaries=chapter_summaries)
    source=Path(snapshot['output_dir'])
    out=_store_root(ctx)/'legacy/render'/key
    if out.is_symlink(): raise ContractError('reader output must not be symlink')
    if out.exists(): shutil.rmtree(out)
    shutil.copytree(source,out)
    browser_report={'status':'not_run','ok':None,'detail':'未执行实质审核','review_enabled':False}
    if check_page:
        browser_report=check_browser_execution(out,node=shutil.which('node'),workspace_root=Path(ctx.workspace.root)).as_dict()
        annotate_reader_check(out,browser_report)
    write_json_atomic(out/'browser-report.json',browser_report)
    from ..blocks.media.composition import reader_projection_binding, reader_projection_status
    state,partial=reader_projection_status(snapshot,browser_report)
    members={str(p.relative_to(out)):digest_file(p) for p in sorted(out.rglob('*')) if p.is_file()}
    projection=digest_of({'snapshot_hash':snapshot['snapshot_hash'],'members':members})
    return {'schema_version':'ReaderProjectionV1','chapter':key,'units':list(units),
        'rendered_units':snapshot['rendered_units'],
        'not_in_scope':[u for u in chapter_units if u not in units],
        'pages':[name for name in members if name.endswith('.html')],'out_dir':str(out),
        'reader_snapshot':snapshot,'reader_projection_hash':projection,'members':members,
        'composition':reader_projection_binding(snapshot),
        'review_outcome':state,'partial':partial,
        'browser_report':browser_report,'report':{'problems':snapshot['problems']}}


def validate_reader_delivery(ctx, projections):
    """Confirm the assembled chapters cover the frozen scope and exported bytes."""
    from ..blocks.media.composition import reader_projection_binding, reader_projection_status
    from ..blocks.render.diagnostics import (_existing_snapshot, processing_record,
        reader_check_html, validate_snapshot_dependencies)
    from ..blocks.render.snapshot_sources import validate_snapshot_sources

    work = _store_root(ctx)
    chapters = [row for row in projections if row['chapter'] != 'book']
    selected = list(ctx.plan.resolved_scope)
    requested = [unit for chapter in chapters for unit in chapter['units']]
    if sorted(requested) != sorted(selected):
        raise ContractError('交付章未逐项覆盖已固定范围')
    state = read_json(work.parent / 'state.json')
    evidence = {}
    for row in projections:
        exported = Path(row['out_dir'])
        snapshot = row['reader_snapshot']
        source = Path(snapshot['output_dir'])
        if (snapshot.get('render_mode') != 'teaching' or snapshot.get('preview_only') is not False
                or not source.resolve().is_relative_to((work / 'reader-snapshots').resolve())
                or _existing_snapshot(source, snapshot['snapshot_hash']) != snapshot
                or row['units'] != snapshot['units'] or row['rendered_units'] != snapshot['rendered_units']):
            raise ContractError('交付快照缺失或与已渲染范围不一致')
        expected_processing = {unit: digest_of(processing_record(state, unit))
                               for unit in snapshot['units']}
        if snapshot['processing_state_hashes'] != expected_processing:
            raise ContractError('reader processing record changed')
        validate_snapshot_dependencies(snapshot)
        validate_snapshot_sources(snapshot, work.parent, ctx.context.parse)
        members = {file.relative_to(exported).as_posix(): digest_file(file)
                   for file in exported.rglob('*') if file.is_file()}
        if (members != row['members'] or row['composition'] != reader_projection_binding(snapshot)
                or row['reader_projection_hash'] != digest_of({'snapshot_hash': snapshot['snapshot_hash'],
                                                             'members': members})):
            raise ContractError('阅读器导出文件或绑定记录已变化')
        for resource in snapshot['resources']:
            name = resource['path']
            if name == 'index.html' and review_enabled():
                expected_html = reader_check_html((source / name).read_text(encoding='utf-8'),
                                                  row['browser_report'])
                if (exported / name).read_text(encoding='utf-8') != expected_html:
                    raise ContractError('exported HTML differs from the snapshot')
            elif members.get(name) != resource['sha256']:
                raise ContractError('reader export resource differs from the snapshot: ' + name)
        review, partial = reader_projection_status(snapshot, row['browser_report'])
        if row['review_outcome'] != review or row['partial'] != partial:
            raise ContractError('构建审核状态与当前证据不一致')
        if row['chapter'] == 'book' and row['units'] != selected:
            raise ContractError('整书入口未覆盖已固定范围')
        missing = [unit for unit in row['units'] if unit not in row['rendered_units']]
        evidence[row['chapter']] = {'units': row['rendered_units'], 'requested_units': row['units'],
            'missing_units': missing, 'coverage_complete': not missing,
            'composition': row['composition'], 'review_outcome': review}
    return evidence


def build_stage(ctx):
    """Assemble and check the reader once all selected unit work has settled."""
    work = _store_root(ctx)
    catalog_path = Path(ctx.context.parse) / 'chapters.json'
    catalog = read_json(catalog_path)
    selected = ctx.plan.resolved_scope
    by_chapter = {row['id']: [] for row in catalog.get('chapters', [])}
    for row in catalog['lesson_units']:
        by_chapter.setdefault(row['chapter'], []).append(str(row['unit_id']))
    chosen = set(selected or ())
    known = {unit for units in by_chapter.values() for unit in units}
    if not chosen or chosen - known:
        return StageResult.blocked('build', '交付须使用仍在当前目录中的固定单元范围')

    from .chapter_summary import summaries_for_build
    # Keep missing or rejected summaries in the coverage report, never as a lesson.
    expected = {node.split(':', 1)[1] for node in ctx.node.requires
                if node.startswith('chapter_summary:')}
    summaries = summaries_for_build(ctx) if expected else {}
    pages = {key: (by_chapter[key], summaries.get(key)) for key in by_chapter if key in expected}
    chapters = {}
    for key, units in by_chapter.items():
        picked = [unit for unit in selected if unit in units]
        if picked:
            if not re.fullmatch(r'[A-Za-z0-9_-]+', key):
                raise ContractError('交付章标识格式无效：' + key)
            chapters[key] = _render_reader_projection(ctx, key=key, units=picked, chapter_units=units,
                chapter_summaries={key: pages[key]} if key in pages else {})
    book_reader = None
    book_error = None
    book_export = work / 'legacy/render/book'
    if len(chapters) > 1:
        try:
            book_reader = _render_reader_projection(ctx, key='book', units=list(selected), chapter_summaries=pages,
                                                    chapter_units=[unit for units in by_chapter.values() for unit in units])
        except Exception as exc:
            reraise_control_error(exc)
            book_error = f'{type(exc).__name__}: {exc}'
    if not book_reader and book_export.is_dir() and not book_export.is_symlink():
        shutil.rmtree(book_export)

    projections = [*chapters.values(), *([book_reader] if book_reader else [])]
    validate_reader_delivery(ctx, projections)
    findings = [{'code': 'book-reader', 'why': book_error}] if book_error else []
    for row in projections:
        findings.extend({'code': 'reader-partial', 'why': str(problem)}
                        for problem in row['report']['problems'])
        findings.extend({'code': 'reader-dependency', 'why': problem}
                        for problem in reader_dependency_problems(row['out_dir']))

    checks = [row['browser_report'] for row in projections] if review_enabled() else []
    partial = bool(book_error or any(row['partial'] for row in projections))
    review = unreviewed()
    enabled = review_enabled()
    if enabled:
        reviews = [row['review_outcome'] for row in projections]
        if book_error:
            checks.append({'status': 'failed', 'ok': False, 'detail': book_error})
            reviews.append(outcome('fail', ['全书阅读入口未生成：' + book_error]))
        for check in checks:
            if check['status'] != 'accepted':
                status = 'fail' if check['status'] == 'failed' else 'skipped'
                reviews.append(outcome(status, [check.get('detail') or '页面尚未核实']))
        review = aggregate_outcomes(reviews)
    accepted = enabled and not partial and review['status'] in REVIEW_PASSED
    entry = book_reader or next(iter(chapters.values()))
    tree = work / 'legacy/render'
    members = {f"{row['chapter']}/{name}": sha for row in projections
               for name, sha in row['members'].items()}
    ref = _emit(ctx, name='build', kind='delivery.scope', file_type='delivery.scope',
        payload={'entrypoint': str(Path(entry['out_dir']) / 'index.html'),
                 'book_reader': book_reader, 'book_reader_error': book_error,
                 'scope_kind': ctx.request.selectors.kind.value, 'chapters': list(chapters),
                 'members': members, 'stage_receipts': chapters, 'preview_available': True,
                 'formally_published': False, 'partial': partial, 'review_enabled': enabled,
                 'review_status': ('passed' if accepted else 'needs_review') if enabled else 'not_run',
                 'review_outcome': review,
                 'offline_acceptance': {'status': ('accepted' if accepted else 'needs_review') if enabled else 'not_run',
                    'passed': all(c['status'] == 'accepted' for c in checks) if enabled else None,
                    'blocked': any(c['status'] in ('blocked', 'not_run') for c in checks),
                    'checks': checks, 'review_enabled': enabled}},
        inputs={'chapters': list(chapters), 'member_digests': members}, findings=findings)
    outputs = tuple(ArtifactRef(book_id=ctx.context.book_id,
        kind='render.html' if name.endswith('.html') else 'render.resource',
        logical_key=f'build:{name}', path=tree / name, producer_stage='build',
        producer_version='reader-projection-v1', dependency_digest=sha).with_content()
        for name, sha in members.items())
    files = dict.fromkeys((str(catalog_path), *(str(work.parent / name)
        for row in projections for name in row['reader_snapshot']['source_hashes'])))
    quality = QualityState.ACCEPTED if accepted else (
        QualityState.NEEDS_REVIEW if enabled else QualityState.NOT_CHECKED)
    return StageResult.ok('build', outputs=(ref, *outputs), findings=findings,
                          quality_state=quality, input_files=tuple(files))
