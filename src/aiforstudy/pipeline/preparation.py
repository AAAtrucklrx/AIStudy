"""Production preparation: fill missing MinerU-derived products inside this run.

Legacy parsing algorithms are reused as explicit adapters. Only deterministic CLI
commands run in subprocesses; model work always receives the shared Gateway client.
Original import directories are never overwritten.
"""
from __future__ import annotations

import shutil
import sys
from dataclasses import replace
from pathlib import Path

from ..contracts.enums import QualityState
from ..contracts.stage import StageResult
from ..core.digest import digest_file, digest_of
from ..core.jsonio import read_json, read_json_soft, write_json_atomic
from ..errors import CapabilityError, ConfigError, ContractError
from ..providers import mineru
from .graph import GRAPH_VERSION, PREPARATION_STAGES
from .preparation_checks import (_declared_source_hash, _verify_local_mineru,
                                 catalog_input_files, check_catalog, parse_input_files)
from .stage_io import _emit, _gateway_client, _legacy


def _tree_hashes(root):
    return {p.relative_to(root).as_posix(): digest_file(p)
            for p in sorted(root.rglob('*')) if p.is_file() and '__pycache__' not in p.parts}


def source_fingerprint(context):
    return digest_of({'revision': context.revision,
                      'sources': {str(s.path): digest_file(s.path) if s.path.is_file() else None
                                  for s in context.sources},
                      'parse': _tree_hashes(context.parse)})


def prepared_context(context):
    """Read-only cache resolution; reuse requires unchanged original inputs and outputs."""
    pointer = context.workspace / 'data/books' / context.book_id / 'prepared/current.json'
    data = read_json_soft(pointer) or {}
    # Graph 11 adds only a downstream chapter stage. Verified v10 preparation
    # inputs remain readable, without upgrading or resuming their original run.
    if (not data or data.get('graph_version') not in ('10.0', GRAPH_VERSION)
            or data.get('source_digest') != source_fingerprint(context)):
        return context
    path = Path(data.get('parse', ''))
    allowed = context.workspace / 'data/books' / context.book_id / 'runs'
    if not path.is_dir() or not path.resolve().is_relative_to(allowed.resolve()):
        return context
    if data.get('files') != _tree_hashes(path):
        return context
    from ..core.source_materials import is_current
    if not is_current(path):
        return context
    return replace(context, parse=path)


def _mutable(ctx):
    if ctx.request.prepare_policy.value == 'reuse':
        raise CapabilityError('prepare=reuse 要求已有完整且新鲜的基础产物；请使用 ensure 补齐')
    services = ctx.services
    target = services.store.work / 'prepared-parse'
    if ctx.context.parse == target:
        return target
    if not target.exists():
        original = services.registry.resolve(ctx.context.book_id)
        services._preparation_source_digest = source_fingerprint(original)
        if ctx.context.parse.is_dir():
            shutil.copytree(ctx.context.parse, target)
        else:
            target.mkdir(parents=True)
    services.context = replace(ctx.context, parse=target)
    ctx.context = services.context
    write_json_atomic(services.store.work / 'preparation-context.json',
                      {'parse': str(target), 'source_digest': getattr(
                          services, '_preparation_source_digest', '')})
    return target


def _cache(ctx):
    if ctx.services.store is None:
        return
    target = ctx.services.store.work / 'prepared-parse'
    if ctx.context.parse != target:
        return
    original = ctx.services.registry.resolve(ctx.context.book_id)
    write_json_atomic(original.workspace / 'data/books' / original.book_id /
                      'prepared/current.json', {
                          'parse': str(target),
                          'source_digest': source_fingerprint(original),
                          'files': _tree_hashes(target),
                          'run_id': ctx.services.store.run_id,
                          'graph_version': GRAPH_VERSION,
                      })


def _run(ctx, module, *args):
    from .stage_io import _repo_root
    ctx.services.cancel.checkpoint()
    command = [sys.executable, '-m', module]
    result = ctx.services.run_subprocess([*command, *map(str, args)],
                                         cwd=_repo_root())
    output = result.stdout.decode('utf-8', 'replace') if isinstance(result.stdout, bytes) else str(result.stdout)
    ctx.log(f'基础准备 {module}', output=output[-1600:])
    if result.returncode:
        raise CapabilityError(f'{module} 失败（{result.returncode}）：{output[-2400:]}')


def _pdf(ctx):
    return next((s.path for s in ctx.context.sources if s.kind == 'pdf' and s.path.is_file()), None)


def _directory_source(context):
    """The same PDF/legacy decision is used by planning and TOC execution."""
    from .stage_io import _legacy
    declared = [s for s in context.sources if s.kind == 'pdf']
    pdf = next((s.path for s in declared if s.path.is_file()), None)
    if declared and pdf is None:
        return None, '注册的 PDF 不可读，不能退回旧目录复核'
    cli = _legacy('blocks.parse.toc.cli')
    if pdf is None:
        # These are imported provenance pointers, not authority to use the
        # source checkout's ROOT or its historical slug→PDF guesses. External
        # sources must be explicitly registered in this workspace's books.json.
        for name, key in (('pdf.path',None),('toc.pdf.json','pdf'),('ingest.json','pdf')):
            pointer = context.parse / name
            raw = (pointer.read_text(encoding='utf-8').strip() if key is None and pointer.is_file()
                   else (read_json_soft(pointer) or {}).get(key,''))
            if not raw:
                continue
            candidate = Path(str(raw)).expanduser()
            if not candidate.is_absolute():
                candidate = context.workspace / candidate
            candidate = candidate.resolve()
            if not candidate.is_relative_to(context.workspace.resolve()) or not candidate.is_file():
                return None, '导入 PDF 指针不属于当前工作区或不可读；请在 books.json 明确登记来源'
            pdf = candidate
            break
    if pdf is None:
        imported_pdf = (any((context.parse / name).is_file() for name in ('pdf.path', 'toc.pdf.json'))
            or bool((read_json_soft(context.parse / 'ingest.json') or {}).get('pdf'))
            or context.parse.name in cli.SLUG_PDF)
        if imported_pdf:
            return None, '导入目录声明了 PDF 但源文件不可读；请恢复 PDF，不能当作非 PDF 历史兼容数据'
    return pdf, None


def _source_contract_required(context):
    return (any(s.kind == 'pdf' for s in context.sources)
            or (context.parse / 'source.blocks.json').is_file())


def _adaptation_needed(context):
    """One freshness predicate shared by read-only planning and MinerU execution."""
    parse = context.parse
    missing = (not (parse / 'document.md').is_file() or
               (not (parse / 'headings.json').is_file() and
                not (parse / 'chapters.json').is_file()))
    if _source_contract_required(context):
        from .stage_io import _legacy
        source_blocks = _legacy('blocks.parse.mineru.source_blocks')
        return missing or not source_blocks.adaptation_is_current(parse, mineru_dir=parse / 'mineru')
    return missing


def _directory_current(parse, pdf):
    cli = _legacy('blocks.parse.toc.cli')
    if not cli.authority_is_current(parse):
        return False
    authority = read_json(parse / 'toc.authority.json')
    if authority.get('method') == 'local':
        return authority.get('pdf_sha256') == digest_file(pdf)
    return _legacy('blocks.parse.toc.dual_source').is_current(parse, pdf)


def preparation_freshness(context, *, refresh=False):
    """Identify the work needed before a catalog can bind selectors."""
    parse = context.parse
    if refresh or not (parse / 'chapters.json').is_file():
        reason = ('显式 refresh 将重建全书基础产物' if refresh
                  else '尚无可解析选择器的章节目录，须先完成全书基础准备')
        return {'invalidates_catalog': True, 'required': dict.fromkeys(PREPARATION_STAGES, reason)}
    reasons = {}
    if _adaptation_needed(context):
        reasons['parse'] = 'MinerU 来源契约缺失或过期，须重建解析来源'
    pdf, problem = _directory_source(context)
    if problem or (pdf is not None and not _directory_current(parse, pdf)):
        reasons['prepare'] = problem or '目录权威缺失或过期，须重新核对目录与正文'
    from ..core.source_materials import is_current
    if not is_current(parse):
        reasons.setdefault('prepare', '原文资料边界缺失或过期，须重新切分')
    else:
        regions = _legacy('blocks.parse.toc.regions')
        try:
            regions.require_teaching_boundaries(regions.build_regions(parse))
        except ValueError as exc:
            reasons.setdefault('prepare', str(exc))
    units = (read_json_soft(parse / 'chapters.json') or {}).get('lesson_units', [])
    if any(u.get('original_text') and not (parse / u['original_text']).is_file() for u in units):
        reasons.setdefault('prepare', '缺少分节原文，须重新导出')
    if 'parse' in reasons:
        reasons.setdefault('prepare', '解析重建后须重新核对目录与正文')
    invalidates = bool(reasons)
    if not (parse / 'body.json').is_file():
        reasons.setdefault('prepare', '缺少正文归属，须重新生成并核验')
    return {'invalidates_catalog': invalidates, 'required': reasons}


def _parse_dependencies(ctx, *modules):
    """MinerU owns source products, not later directory material exports."""
    from .stage_io import _repo_root
    paths = [ctx.context.parse / name for name in (
        'source.blocks.json', 'document.md', 'headings.json', 'figures.json')]
    for module in modules:
        paths.extend(sorted((_repo_root() / 'blocks/parse' / module).glob('*.py')))
    return tuple(str(path) for path in paths)


def _mineru_token(workspace):
    return mineru.resolve_api_token(secret_paths=(workspace.root / '.secrets/mineru.env',))[0]


def parse_stage(ctx):
    """Acquire a PDF parse or verify its local source and layout."""
    ctx.services.cancel.checkpoint()
    try:
        source_hash, source_from = _declared_source_hash(ctx)
    except CapabilityError as exc:
        return StageResult.blocked('parse', str(exc))
    refresh = ctx.request.prepare_policy.value == 'refresh'
    decision = mineru.decide(ctx.workspace, ctx.context.parse,
                             source_hash=source_hash, refresh=refresh,
                             allow_api=ctx.services.control.policy.allow_real_services)
    if decision.blocked:
        local, _ = mineru.local_result_present(ctx.context.parse)
        if (local and not refresh) or not (ctx.services.providers.mineru and _pdf(ctx)):
            return StageResult.blocked('parse', decision.reason)
    if decision.route == mineru.ROUTE_REUSE:
        if source_hash and not decision.recorded_source_hash:
            return StageResult.blocked('parse', '已有 MinerU 产物缺源哈希；请核对来源或显式 refresh')
        verification = _verify_local_mineru(ctx.context.parse)
        if not verification["ok"]:
            return StageResult.blocked('parse', verification["reason"])
    needs_adapt = _adaptation_needed(ctx.context)
    if (needs_adapt or decision.route != mineru.ROUTE_REUSE) and ctx.request.prepare_policy.value == 'reuse':
        return StageResult.blocked('parse', 'MinerU 适配/来源契约已过期；请使用 ensure 在运行副本中重建')
    fetched = decision.route != mineru.ROUTE_REUSE
    if fetched:
        pdf = _pdf(ctx)
        if pdf is None:
            return StageResult.blocked('parse', 'MinerU API 获取需要注册表中可读取的 PDF')
        parse = _mutable(ctx)
        ctx.services.cancel.checkpoint()
        fetcher = ctx.services.providers.mineru or _legacy('blocks.parse.mineru.fetch').fetch
        def checkpoint():
            ctx.services.cancel.checkpoint()
            ctx.services.control.check()
        checkpoint()
        timeout = ctx.services.control.policy.api_deadline_seconds
        record = fetcher(pdf, parse, checkpoint=checkpoint, token=_mineru_token(ctx.workspace), refetch=refresh,
                         timeout_s=None if timeout is None else max(1, int(timeout)), log=ctx.log)
        write_json_atomic(ctx.services.store.work / 'mineru-fetch.json', {
            'service': 'mineru', 'source_hash': source_hash,
            'record': record,
        })
        ctx.services.cancel.checkpoint()
        needs_adapt = True
        # A new MinerU response invalidates all derived parse products, only in this run's copy.
        for name in ('toc.v2.json', 'toc.review.json', 'toc.decisions.json', 'body.json',
                     'chapters.json', 'structure.json',
                     'original_text', '_norm', 'source_materials.json'):
            path = parse / name
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
    if needs_adapt:
        replay_adapter = _legacy('blocks.parse.toc.replay')
        pdf = _pdf(ctx)
        cached_directory = replay_adapter.capture(ctx.context.parse, pdf) if pdf else None
        parse = _mutable(ctx)
        adapter = _legacy('blocks.parse.mineru.adapt')
        # Remove stale cuts even if adaptation fails. Original imported products
        # are untouched; directory model evidence is retained for safe local replay.
        removed = _legacy('blocks.parse.toc.cli').invalidate_derived(parse)
        ctx.log('MinerU 适配契约变化，重建来源层并失效旧切分', removed=removed)
        result = adapter.adapt(parse / 'mineru', parse, book_title=ctx.context.title, pdf=_pdf(ctx))
        problems = (result.audit.get('checks') or {}).get('hard_rules') or []
        if problems:
            return StageResult.failed('parse', 'MinerU 适配硬规则失败：' + str(problems))
        layout = adapter.find_layout(parse / 'mineru')
        write_json_atomic(parse / 'ingest.json', {'route': 'mineru',
            'source_sha256': source_hash, 'mineru': {
                'layout_sha256': digest_file(layout).removeprefix('sha256:')}})
        if cached_directory:
            receipt = replay_adapter.replay(parse, pdf, cached_directory, log=ctx.log)
            ctx.log('检查已复核目录证据能否离线回放',
                    status=(receipt or {}).get('status', 'inputs_changed'))
    parse = ctx.context.parse
    recorded = mineru.recorded_source_hash(parse)
    verification = _verify_local_mineru(parse)
    if not verification['ok']:
        return StageResult.blocked('parse', verification['reason'])
    ref = _emit(ctx, name='parse', kind='parse.mineru', file_type='parse_mineru',
                payload={'route': 'api' if fetched else decision.route, 'source_hash': source_hash,
                         'source_hash_from': source_from, 'recorded_source_hash': recorded,
                         'layout_verification': verification},
                inputs={'source_hash': source_hash, 'layout': verification})
    return StageResult.ok('parse', outputs=(ref,), quality_state=QualityState.ACCEPTED,
                          input_files=(*parse_input_files(ctx, 'mineru', 'ingest.json'),
                                       *_parse_dependencies(ctx, 'mineru', 'toc')))


def _ensure_directory(ctx):
    pdf, problem = _directory_source(ctx.context)
    if problem:
        raise CapabilityError(problem)
    if pdf is None:
        if not (ctx.context.parse / 'toc.v2.json').is_file():
            raise CapabilityError('非 PDF 导入缺少已有目录')
        return
    parse = ctx.context.parse
    if _directory_current(parse, pdf):
        return
    parse = _mutable(ctx)
    cli = _legacy('blocks.parse.toc.cli')
    dual = _legacy('blocks.parse.toc.dual_source')
    cli._remember_pdf(parse, pdf)
    cli.invalidate_derived(parse)

    if dual.is_current(parse, pdf):
        report = cli.write_authority(parse, read_json(parse / 'toc.v2.json'))
    else:
        try:
            toc, exclusions = dual.local_directory(parse, pdf)
            write_json_atomic(parse / 'toc.v2.json', toc)
            write_json_atomic(parse / 'toc.excluded.json', exclusions)
            report = cli.write_authority(parse, toc, local_pdf_hash=digest_file(pdf))
        except (ConfigError, ContractError, OSError, ValueError) as exc:
            report = {'status': 'needs_review', 'problems': [str(exc)]}
        if report['status'] == 'accepted' and not report['unresolved_exclusions']:
            ctx.log('目录与正文、习题边界已在本地核对')
            return
        client, _ = _gateway_client(ctx, role='toc_review', bucket='prepare')
        if client is None:
            cli.invalidate_derived(parse)
            raise CapabilityError(f"目录需要模型复核，请配置 toc_review。问题："
                                  f"{report.get('problems') or report.get('unresolved_exclusions')}")
        cli.invalidate_derived(parse)
        client.scope_kind = 'book'
        report = dual.generate_directory(parse, pdf, client, log=ctx.log)
        if report['status'] == 'accepted':
            report = cli.write_authority(parse, read_json(parse / 'toc.v2.json'))
    if report['status'] != 'accepted':
        raise CapabilityError('目录复核尚未完成：' + str(report['problems']))


def prepare_stage(ctx):
    """Build and validate the catalog, original text and exercise boundaries."""
    from ..core.source_materials import is_current, write_source_materials

    ctx.services.cancel.checkpoint()
    try:
        _ensure_directory(ctx)
        parse = ctx.context.parse
        if not is_current(parse):
            parse = _mutable(ctx)
            write_source_materials(parse)
            for name in ('document.selected.md', 'source.projection.json', 'structure.json',
                         'structured.anchor3.md', 'chapters.json', 'body.json', 'original_text', '_norm'):
                path = parse / name
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
        regions = _legacy('blocks.parse.toc.regions')
        regions.require_teaching_boundaries(regions.build_regions(parse))

        catalog = read_json_soft(parse / 'chapters.json') or {}
        missing_text = any(row.get('original_text') and not (parse / row['original_text']).is_file()
                           for row in catalog.get('lesson_units', []))
        if not catalog or missing_text:
            parse = _mutable(ctx)
            if not (parse / 'structured.anchor3.md').is_file():
                decisions = parse / 'toc.decisions.json'
                if not decisions.is_file():
                    raise CapabilityError('缺目录权威 toc.decisions.json，无法切分原文')
                _run(ctx, 'blocks.parse.structure.cli', 'structure', parse / 'document.md',
                     '--out', parse, '--authority', decisions)
            from ..providers.normalizer import normalize
            ctx.services.cancel.checkpoint()
            normalize(parse / 'structured.anchor3.md', parse / '_norm')
            _run(ctx, 'blocks.parse.export.cli', parse / '_norm/sources/normalized-source.jsonl',
                 '--out', parse, '--title', ctx.context.title)
            (parse / 'body.json').unlink(missing_ok=True)
        if not (parse / 'body.json').is_file():
            parse = _mutable(ctx)
            _run(ctx, 'blocks.parse.toc.cli', 'body', parse)
        payload, findings, errors, pending = check_catalog(ctx)
    except (CapabilityError, ConfigError, ContractError, ValueError) as exc:
        return StageResult.blocked('prepare', str(exc))

    inputs = dict.fromkeys((*catalog_input_files(ctx),
        *parse_input_files(ctx, 'document.md', 'headings.json', 'toc.excluded.json',
                           'toc.preflight.json', 'toc-images', 'exercises.json', unit_sources=True)))
    pdf, _ = _directory_source(ctx.context)
    if pdf:
        inputs[str(pdf)] = None
    if not errors and ctx.services.control.policy.format_source_materials:
        from .source_format_stage import format_source_materials
        formatted, format_findings, format_inputs = format_source_materials(ctx)
        payload['formatted_materials'] = formatted
        findings.extend(format_findings)
        inputs.update(dict.fromkeys(format_inputs))
    ref = _emit(ctx, name='prepare', kind='parse.catalog', file_type='parse_catalog', payload=payload,
                inputs={'files': {name: digest_file(Path(name)) for name in inputs if Path(name).is_file()}},
                findings=findings)
    if errors:
        return StageResult.failed('prepare', '目录与原文对账失败：' + '；'.join(errors),
                                  outputs=(ref,), findings=findings, quality_state=QualityState.REJECTED)
    if not pending:
        _cache(ctx)
    return StageResult.ok('prepare', outputs=(ref,), findings=findings, input_files=tuple(inputs),
                          quality_state=QualityState.NEEDS_REVIEW if pending else QualityState.ACCEPTED)
