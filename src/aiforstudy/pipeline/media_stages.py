"""Graph-v5 production stages: approved content → requests → resources → view.

No stage reads a legacy lesson as fallback. Backend calls are strictly per request.
"""
from __future__ import annotations
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from copy import deepcopy
from pathlib import Path
import shutil
from ..contracts.artifact import ArtifactRef
from ..contracts.enums import QualityState
from ..contracts.review import REVIEW_PASSED, REVIEW_STATUSES
from ..contracts.stage import StageResult
from ..core.digest import digest_file,digest_of
from ..core.jsonio import read_json,read_json_soft,write_json_atomic
from ..core.resource_files import verified_resource_file
from ..core.review_mode import unreviewed, review_enabled
from ..errors import CapabilityError,ContractError
from ..blocks.media.media_requirements import content_hash,validate_requirements
from ..blocks.media.media_planning import plan_media_requirements
from ..blocks.media.execution import execute_static
from ..blocks.media.dependencies import resource_dependencies
from ..blocks.media.evidence_digest import manifest_digest
from .services import reraise_control_error
from ..blocks.content.review_outcome import content_identity, outcome, aggregate_outcomes, media_outcome


def _root(ctx):
    return Path(ctx.services.store.work) if ctx.services.store else Path(ctx.workspace.root)/'.cache/release'


def _path(ctx,stage,unit=None): return _root(ctx)/'products'/stage/(str(unit or ctx.node.scope_key)+'.json')


def _load(ctx,stage,unit=None):
    path=_path(ctx,stage,unit)
    if not path.is_file(): raise ContractError('缺本次运行产物：'+str(path))
    payload=read_json(path)['payload']
    return payload


def _load_content(ctx):
    from .content_stages import load_content, _frozen_context
    from ..blocks.content.content_policy import load_content_policy
    content,_=load_content(ctx)
    context=_frozen_context(ctx)
    return content,content_identity(content,context['reference_catalog'],
        policy_digest=load_content_policy(context['learner_profile']).digest)


def _content_outcome(ctx,content):
    audit=(read_json_soft(_path(ctx,'text_audit')) or {}).get('payload') or {}
    summary = audit.get('review_outcome') or {}
    if audit.get('content_hash') == content_hash(content) and summary.get('status') in REVIEW_STATUSES:
        return deepcopy(summary)
    return outcome('skipped', ['尚无当前正文审核结果'])


def _load_author_media(ctx,content,*,allow_stale=False):
    from .content_stages import load_author_media
    return load_author_media(ctx,content,allow_stale=allow_stale)


def _client(ctx,role,bucket):
    from .stage_io import _gateway_client
    return _gateway_client(ctx,role=role,bucket=bucket)[0]


def _source_assets(ctx):
    """Expose actual indexed source files and the bounded curated library, never infer jobs."""
    parse=Path(getattr(ctx.context,'parse','') or '.')
    source=[]; seen=set()
    for index_name,field in [('images.json','images'),('figures.json','figures')]:
        payload=read_json_soft(parse/index_name) or {}
        for raw in payload.get(field) or []:
            identity=raw.get('id')
            if not identity or identity in seen: continue
            resource=raw.get('file') or raw.get('page_image')
            if not resource: continue
            file=(parse/str(resource)).resolve()
            if not file.is_relative_to(parse.resolve()) or not file.is_file() or file.is_symlink(): continue
            row={'asset_id':identity,'origin':'textbook','index':index_name,'metadata':deepcopy(raw),'file_hash':digest_file(file)}
            row['hash']=digest_of(row); source.append(row); seen.add(identity)
    # Legacy canned diagrams have no approved-object binding. Do not advertise
    # them as production-capable assets; historical outputs remain readable.
    return {'source_images':source,'library':[]}



def _source_context(ctx):
    parse=Path(getattr(ctx.context,'parse','') or '.')
    catalog=read_json_soft(parse/'chapters.json') or {}
    unit=next((r for r in catalog.get('lesson_units') or [] if str(r.get('unit_id'))==str(ctx.node.scope_key)),{})
    relative=unit.get('original_text')
    path=(parse/str(relative or '')).resolve()
    if not relative or not path.is_relative_to(parse.resolve()) or not path.is_file(): return {'source_text':'','source_hash':None}
    return {'source_text':path.read_text(encoding='utf-8'),'source_hash':digest_file(path)}


def _capabilities(ctx):
    from ..checks.offline import _browser_executable
    caps=getattr(ctx.services,'capabilities',None)
    raw=caps.identity_dict() if caps else {}
    kinds=['source_image']
    manim_available=bool(caps and 'manim' in caps.render_backends())
    if manim_available and _browser_executable(Path(ctx.workspace.root)): kinds+=['drawing']
    if manim_available: kinds.append('animation')
    from ..blocks.interaction.spec import interaction_capabilities
    from .interaction_runtime import interaction_runtime_inputs
    content,_ = _load_content(ctx)
    interaction=interaction_capabilities(content, **interaction_runtime_inputs(ctx))
    return {'kinds':kinds,'backends':raw,'interaction':interaction['available'],
        'interaction_targets':interaction['targets'],'interaction_reader_protocol':interaction['reader_protocol'],
        'code_generation':'GeneratedMediaCodeV1','static_renderer':'api-manim-still-python-v1',
        'animation_renderer':'api-manim-python-v1','source_assets':_source_assets(ctx),'source_context':_source_context(ctx)}


def _emit(ctx,stage,payload,kind,inputs,unit=None):
    from .stage_io import _emit as emit
    return emit(ctx,name=stage,kind=kind,file_type=kind,payload=payload,inputs=inputs,path=_path(ctx,stage,unit))


def _boundary(ctx,exc,outputs=()):
    reraise_control_error(exc)
    ref=_emit(ctx,ctx.node.stage,{'unit_id':str(ctx.node.scope_key),
        'review_outcome':outcome('fail', [f'{type(exc).__name__}: {exc}']),
        'missing':[{'object_id':str(ctx.node.scope_key),'reason':str(exc)}]},'stage.partial',{'error':str(exc)})
    outputs=(*outputs,ref)
    return StageResult.blocked(ctx.node.stage,f'{type(exc).__name__}: {exc}',outputs=outputs)


def _checkpoint(ctx):
    ctx.services.cancel.checkpoint(); ctx.services.control.check()


def _source_image(ctx,request,target):
    from .stage_io import _legacy
    image_id=request.get('source_image_id')
    asset=next((r for r in _source_assets(ctx)['source_images'] if r['asset_id']==image_id),None)
    source=asset['metadata'] if asset else None
    if source is None: raise ContractError('source_image_id 不在教材图片索引')
    base=Path(ctx.context.parse).resolve()
    for key in ('file','page_image'):
        if source.get(key):
            path=base/str(source[key])
            if not path.resolve().is_relative_to(base) or path.is_symlink(): raise ContractError('教材图资源越界或符号链接')
    if not _legacy('build').crop_figure(base,source,target): raise CapabilityError('教材图片缺文件/裁图区域')
    from PIL import Image
    with Image.open(target) as image: normalized=image.convert('RGB')
    normalized.save(target,format='PNG')
    return {'asset_id':asset['asset_id'],'asset_hash':asset['hash'],'source_file_hash':asset['file_hash'],
            'output_hash':digest_file(target),'origin':'textbook','transform':'normalize'}


def _limited_media_request(ctx, request, content, approval, capabilities, previous):
    """Keep one resource's generation, review and bounded repair in one worker."""
    _checkpoint(ctx)
    rid=request['request_id']
    client=_client(ctx,'figures','figures')
    reviewer=_client(ctx,'judge','figures') if review_enabled() else None
    for bound_client in (client,reviewer):
        if hasattr(bound_client,'resource_id'):
            bound_client.resource_id=rid
    dependencies=resource_dependencies(ctx,request,capabilities)
    resource_dir=_root(ctx)/'media'/str(ctx.node.scope_key)/rid
    if request['kind'] in ('drawing','animation'):
        from ..blocks.media.code_execution import execute_code
        row=execute_code(request,content=content,approval=approval,out_dir=resource_dir,
            client=client,reviewer=reviewer,workspace_root=ctx.workspace.root,
            cancel=ctx.services.cancel,previous=previous,dependencies=dependencies,
            max_rounds=ctx.services.control.policy.content_repair_rounds_per_object)
    else:
        row=execute_static(request,content=content,approval=approval,
            source_assets=capabilities['source_assets'],out_dir=resource_dir,
            client=client,reviewer=reviewer,workspace_root=ctx.workspace.root,
            source_image=lambda req,path:_source_image(ctx,req,path))
    if row.get('resources') and not row.get('review_outcome'):
        if review_enabled():
            from ..blocks.media.validation import validate_media
            from ..blocks.media.code_execution import _apply_review
            _apply_review(row,validate_media(request,row,client=reviewer,
                workspace_root=ctx.workspace.root,content=content))
        else:
            row.update(state='fulfilled', review_outcome=unreviewed(), review_enabled=False)
    for resource in row['resources']:
        verified_resource_file(row['source_dir'], resource)
    row.setdefault('review_outcome', media_outcome(row))
    return row


def _parallel_media_results(ctx, requests, produce):
    # The same resource directory and persisted attempt budget must have one owner.
    # Keep the existing final-manifest rule: the last row for an identity wins.
    unique={request['request_id']:request for request in requests}
    if not unique: return
    policy=getattr(ctx.services.control,'policy',None)
    limit=min(len(unique),max(1,int(getattr(policy,'media_resource_parallelism',3))))
    remaining=iter(unique.values())
    pool=ThreadPoolExecutor(max_workers=limit,thread_name_prefix='media-resource')
    pending={}
    try:
        while True:
            while len(pending)<limit:
                _checkpoint(ctx)
                request=next(remaining,None)
                if request is None: break
                future=pool.submit(copy_context().run,produce,request)
                pending[future]=request
            if not pending: break
            done,_=wait(pending,return_when=FIRST_COMPLETED)
            # Consume this batch before adding work, so control errors propagate first.
            for future in done:
                yield pending.pop(future),future
    finally:
        for future in pending: future.cancel()
        pool.shutdown(wait=True,cancel_futures=True)


def run_unit_media(ctx, *, plan_only=False):
    """Compile local specs, then produce and review each request independently."""
    results = None
    try:
        _checkpoint(ctx)
        content, approval = _load_content(ctx)
        upstream = _content_outcome(ctx, content) if review_enabled() else unreviewed()
        if upstream['status'] == 'fail':
            return StageResult.blocked(ctx.node.stage, '正文审核失败，媒体制作已停止')
        capabilities = _capabilities(ctx)
        plan = plan_media_requirements(content, approval, author_requirements=_load_author_media(ctx, content),
            capabilities=capabilities, book_id=ctx.context.book_id)
        if plan_only:
            ref = _emit(ctx, 'media_plan', plan, 'media.requirements', {'content_hash': content_hash(content)})
            return StageResult.ok(ctx.node.stage, outputs=(ref,))
        if _load(ctx, 'media_plan') != plan:
            raise ContractError('媒体规格或制作能力已改变')
        previous = (read_json_soft(_path(ctx, 'figures')) or {}).get('payload') or {}
        prior_rows = {row['request_id']: row for row in previous.get('requests', [])}
        requests = plan['requests']
        results = _parallel_media_results(ctx, requests, lambda request: _limited_media_request(
            ctx, request, content, approval, capabilities, prior_rows.get(request['request_id'])))
        rows = {}
        for request, future in results:
            _checkpoint(ctx)
            rid = request['request_id']
            try:
                rows[rid] = future.result()
            except Exception as exc:
                reraise_control_error(exc)
                reason = f'{type(exc).__name__}: {exc}'
                rows[rid] = {'request_id': rid, 'kind': request['kind'], 'request_hash': digest_of(request),
                    'criteria_digest': request['criteria_digest'], 'state': 'failed', 'reason': reason, 'resources': [],
                    'review_outcome': outcome('fail', [reason])}
        ordered = [rows[request['request_id']] for request in requests]
        review = aggregate_outcomes([upstream, *(row['review_outcome'] for row in ordered)])
        payload = {'schema_version': 'MediaManifestV2', 'unit_id': content['unit_id'],
            'content_hash': content_hash(content), 'requirements_hash': digest_of(plan), 'requests': ordered,
            'review_outcome': review, 'review_enabled': review_enabled(),
            'animation_payload': {content['unit_id']: [
                {**row['animation'], 'source_dir': row['source_dir']} for row in ordered
                if row.get('animation') and row['resources']]}}
        ref = _emit(ctx, 'figures', payload, 'figure.svg', {'requirements_hash': digest_of(plan)})
        files = tuple(str(Path(row['source_dir']) / resource['relative_path'])
                      for row in ordered for resource in row['resources'])
        kwargs = {'outputs': (ref,), 'input_files': (*files, str(_path(ctx, 'media_plan'))),
                  'findings': [*review['warnings'], *review['issues']]}
        if any((row.get('validation') or {}).get('review_failure') for row in ordered):
            kwargs['findings'].append({'code': 'REVIEW_INCOMPLETE'})
        if review['status'] == 'fail':
            return StageResult.failed(ctx.node.stage, '媒体制作或审核失败', quality_state=QualityState.REJECTED, **kwargs)
        return StageResult.ok(ctx.node.stage, quality_state=_review_quality(review), **kwargs)
    except Exception as exc:
        return _boundary(ctx, exc)
    finally:
        if results is not None:
            results.close()


def media_plan_stage(ctx):
    return run_unit_media(ctx, plan_only=True)


def figures_stage(ctx):
    return run_unit_media(ctx)


def _review_quality(review):
    if review['status'] in REVIEW_PASSED:
        return QualityState.ACCEPTED
    return QualityState.NEEDS_REVIEW if review_enabled() else QualityState.NOT_CHECKED


def audit_stage(ctx):
    """Expose the media loop's result at the existing audit entry point."""
    _checkpoint(ctx)
    manifest = _load(ctx, 'figures')
    review = manifest['review_outcome']
    ref = _emit(ctx, 'audit', {
        'content_hash': manifest['content_hash'], 'requirements_hash': manifest['requirements_hash'],
        'manifest_hash': manifest_digest(manifest), 'review_enabled': review_enabled(), 'review_outcome': review,
    }, 'audit.unit', {'manifest_hash': manifest_digest(manifest)})
    return StageResult.ok(ctx.node.stage, outputs=(ref,), quality_state=_review_quality(review))


def interaction_stage(ctx):
    try:
        _checkpoint(ctx); content,approval=_load_content(ctx); requirements=_load(ctx,'media_plan')
        validate_requirements(requirements,content,approval,capabilities=_capabilities(ctx))
        assignments=[d for d in requirements['decisions'] if d.get('handled_by')=='interaction']
        payload={'schema_version':'InteractionResultV2','content_hash':content_hash(content),'requirements_hash':digest_of(requirements),'models':[],'results':[],'policy':'media-plan-delegation-v1','evidence':'媒体规划没有委派交互目标' if not assignments else ''}
        if assignments:
            from .stage_io import _legacy
            generator=_legacy('model_generate'); client=_client(ctx,'interaction','interaction')
            if client is None: raise CapabilityError('委派交互目标缺 interaction 传输')
            generated=generator.generate_assigned_models(content,assignments=assignments,client=client,
                unit_id=content['unit_id'],reference_catalog=approval.get('reference_catalog'),
                requirements_hash=digest_of(requirements))
            payload.update(generated)
        from ..blocks.interaction.spec import validate_assignment_coverage
        report=validate_assignment_coverage(requirements,payload,content_hash(content),structural=True)
        payload['mounts']=[]
        if report['ok']:
            from ..blocks.interaction.placements import bind_interaction_placements
            try:
                payload['mounts']=bind_interaction_placements(content,requirements,payload,structural=True)
            except ContractError as exc:
                from ..blocks.media.check_report import check_report
                report=check_report(inputs={'interaction':payload,'content':content},rules=('INTERACTION_PLACEMENT',),
                    issues=[{'code':'INTERACTION_PLACEMENT','rule_id':'INTERACTION_PLACEMENT','message':str(exc)}])
        payload['report']=report
        payload['structural_status']='usable' if report['ok'] else 'invalid'
        payload['review_outcome']=unreviewed()
        payload.update(review_enabled=review_enabled(),review_status='not_run')
        ref=_emit(ctx,'interaction',payload,'interaction.unit',{'content_hash':content_hash(content),'requirements_hash':digest_of(requirements)})
        return StageResult.ok(ctx.node.stage,outputs=(ref,),quality_state=QualityState.NOT_CHECKED if report['ok'] else QualityState.NEEDS_REVIEW,findings=[{'code':'interaction-assignment','why':p} for p in report['problems']],input_files=(str(_path(ctx,'media_plan')),str(_path(ctx,'text_audit'))))
    except Exception as exc: return _boundary(ctx,exc)


def _copy_static_resources(row,unit_id,figures_dir):
    """Every unit/request has a namespace; verify bytes before and after copy."""
    if any('/' in identity or identity in ('.','..') for identity in (str(unit_id),str(row['request_id']))): raise ContractError('媒体命名空间身份不能包含路径')
    destination=Path(figures_dir)/str(unit_id)/row['request_id']; destination.mkdir(parents=True,exist_ok=True)
    paths={}
    for resource in row['resources']:
        from ..core.resource_files import relocated_source_dir
        rel=resource['relative_path']; source=relocated_source_dir(row['source_dir'],row['resources'])/rel  # 修改计划 F1
        if Path(rel).is_absolute() or '..' in Path(rel).parts or not source.is_file() or source.is_symlink() or digest_file(source)!=resource['sha256']: raise ContractError('组合复制前资源字节/路径不一致')
        target=destination/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
        if digest_file(target)!=resource['sha256']: raise ContractError('组合复制后资源字节不一致')
        paths[rel]=str(target)
    entry=deepcopy(row['entry']);field='svg' if row.get('svg') else 'file'
    entry[field]='figures/'+str(unit_id)+'/'+row['request_id']+'/'+str(row.get('svg') or row.get('image'))
    return entry,paths


def _render_reader_projection(ctx, *, key, units, chapter_units):
    """Export one current reader scope; chapters and the book use identical code."""
    _checkpoint(ctx)
    from ..blocks.render.diagnostics import build_reader_snapshot, annotate_reader_check
    from ..checks.offline import check_browser_execution
    check_page=review_enabled()
    run=_root(ctx).parent
    snapshot=build_reader_snapshot(run,unit_ids=list(units),out_dir=_root(ctx)/'reader-snapshots'/key,
        parse_root=Path(ctx.context.parse),require_complete_units=True)
    source=Path(snapshot['output_dir'])
    out=_root(ctx)/'legacy/render'/key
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


def render_stage(ctx):
    """Gather terminal local products through the same immutable reader as preview."""
    try:
        _checkpoint(ctx)
        check_page=review_enabled()
        catalog_path=Path(ctx.context.parse)/'chapters.json'
        catalog=read_json(catalog_path)
        selected=ctx.plan.resolved_scope
        if selected is None: raise ContractError('render 必须冻结 resolved_scope')
        known={str(row['unit_id']) for row in catalog.get('lesson_units',[])}
        if set(selected)-known: raise ContractError('所选单元已从当前目录消失，不能缩小交付范围')
        chapter=str(ctx.node.scope_key)
        chapter_units=[str(r['unit_id']) for r in catalog.get('lesson_units',[]) if str(r.get('chapter'))==chapter]
        units=[u for u in selected if u in chapter_units]
        if not units: raise ContractError('当前章没有所选单元')
        payload=_render_reader_projection(ctx,key=chapter,units=units,chapter_units=chapter_units)
        run=_root(ctx).parent
        out=Path(payload['out_dir'])
        snapshot=payload['reader_snapshot']
        browser_report=payload['browser_report']
        projection=payload['reader_projection_hash']
        state=payload['review_outcome']
        ref=_emit(ctx,'render',payload,'render.chapter',{'reader_projection_hash':projection,
            'chapters':digest_file(catalog_path)},chapter)
        outputs=(ref,)+tuple(ArtifactRef(book_id=ctx.context.book_id,
            kind='render.html' if p.suffix=='.html' else 'render.resource',
            logical_key=f'render:{chapter}/{p.relative_to(out)}',path=p,producer_stage='render',
            producer_version='reader-projection-v1',dependency_digest=projection).with_content()
            for p in out.rglob('*') if p.is_file())
        findings=[{'code':'reader-partial','why':str(p)} for p in snapshot['problems']]
        if check_page and not browser_report['ok']: findings.append({'code':'browser','why':browser_report.get('detail','')})
        return StageResult.ok(ctx.node.stage,outputs=outputs,
            quality_state=QualityState.NOT_CHECKED if not check_page else QualityState.ACCEPTED if state['status'] in REVIEW_PASSED and browser_report['ok'] else QualityState.NEEDS_REVIEW,
            findings=findings,input_files=(str(catalog_path),)+tuple(str(run/name) for name in snapshot['source_hashes']))
    except Exception as exc: return _boundary(ctx,exc)
