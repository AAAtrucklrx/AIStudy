"""Single media acceptance service: real bytes, target-size pixels, frozen criteria.

A renderer's successful execution is not an approval. This service independently
collects current resource evidence and gives the same immutable items to the
reviewer on first review and every repair. Missing review stays needs_review.
"""
from __future__ import annotations
from copy import deepcopy
import base64
import json
import os
from pathlib import Path
import re
import subprocess

from ...core.digest import digest_file, digest_of, digest_text
from ...core.review_mode import unreviewed, review_enabled
from ...errors import CapabilityError, ContractError
from .svg_safety import safe_svg as _safe_svg
from ...core.resource_files import verified_resource_file as _safe_file
from .evidence_digest import manifest_digest
from .media_requirements import validate_criteria
from .review_policy import (DEFAULT_DISPLAY_PROFILES, code_review_criteria,
                            media_review_policy, animation_step_caption_criterion)


def _is_code_product(result):
    program=result.get('candidate_spec')
    return ('code_product' in result or result.get('kind')=='drawing'
            or isinstance(program,dict) and program.get('schema_version')=='GeneratedMediaCodeV1')


def _validate_code_binding(request,result):
    """Validate frozen input identity, never infer correctness of Python pixels."""
    from .code_contracts import validate_media_code
    from ..math import parse_math_model
    product=result.get('code_product')
    fields={'schema_version','program_hash','code_hash','context_digest','backend',
            'input_binding_status','mathematical_status','object_bindings','steps'}
    if not isinstance(product,dict) or set(product)!=fields or product.get('schema_version')!='GeneratedMediaProductV1':
        raise ContractError('缺完整 GeneratedMediaProductV1 冻结代码产物')
    program=validate_media_code(result.get('candidate_spec'),request)
    if (product['program_hash']!=digest_of(program) or result.get('spec_hash')!=product['program_hash']
            or product['code_hash']!=digest_text(program['code']) or product['backend']!=program['backend']
            or product['object_bindings']!=program['object_bindings'] or product['steps']!=program['steps']):
        raise ContractError('代码/程序摘要或对象/步骤绑定与当前产物不一致')
    if (not isinstance(product['context_digest'],str) or not re.fullmatch(r'sha256:[0-9a-f]{64}',product['context_digest'])
            or product['context_digest']!=result.get('math_context_digest')):
        raise ContractError('代码产物未绑定当前批准数学上下文摘要')
    if product['input_binding_status']!='pass' or product['mathematical_status']!='requires_visual_review':
        raise ContractError('代码产物只可声明输入绑定，不能自报画面数学通过')
    dependencies=result.get('approved_dependencies') or []
    expected=request.get('dependency_paths') or []
    if (not isinstance(dependencies,list) or any(not isinstance(d,dict) for d in dependencies)
            or not expected or len(dependencies)!=len(expected)
            or {d.get('pointer') for d in dependencies}!={d.get('pointer') for d in expected}
            or any(d.get('hash')!=next((e.get('hash') for e in expected if e.get('pointer')==d.get('pointer')),None)
                   or digest_of(d.get('value'))!=d.get('hash') for d in dependencies)):
        raise ContractError('代码审核缺冻结批准依赖或依赖值/摘要已变化')
    models={}
    for dep in dependencies:
        if re.fullmatch(r'/math_models/\d+',dep['pointer']):
            model=parse_math_model(dep['value'])
            if model.model_id in models: raise ContractError('重复批准数学模型证据')
            models[model.model_id]=model
    for ref in request.get('math_model_refs') or []:
        if ref['model_id'] not in models or models[ref['model_id']].digest!=ref['digest']:
            raise ContractError('代码缺当前数学模型的批准内容与摘要')
    for binding in product['object_bindings']:
        if binding['model_id'] not in models: raise ContractError('代码对象缺批准模型证据')
        models[binding['model_id']].object_by_id(binding['object_id'])
    if request['kind']=='animation':
        animation=result.get('animation') or {}
        if animation.get('spec_hash')!=product['program_hash']:
            raise ContractError('实际动画未绑定当前代码程序摘要')
        actual=animation.get('steps')
        if not isinstance(actual,list) or len(actual)!=len(program['steps']):
            raise ContractError('实际动画步骤遗漏或新增，未覆盖冻结作者步骤')
        previous_end=0
        for declared,step in zip(program['steps'],actual):
            if not isinstance(step,dict) or any(step.get(k)!=v for k,v in declared.items()):
                raise ContractError('实际动画步骤/作者索引/字幕/观察与冻结程序不一致')
            start,end=step.get('start'),step.get('end')
            if (type(start) not in (int,float) or type(end) not in (int,float)
                    or not 0<=start<end or abs(start-previous_end)>.002):
                raise ContractError('实际动画步骤时间缺失、不连续或无效')
            previous_end=end
    return product


def _code_math_report(result,*,accepted,input_ok,verdicts):
    product=result.get('code_product') or {}
    if not isinstance(product,dict): product={}
    return {'status':'pass' if accepted else 'needs_review',
            'basis':'approved_inputs_and_visual_review' if accepted else 'approved_inputs_only' if input_ok else 'unverified_inputs',
            'input_binding_status':'pass' if input_ok else 'fail','formal_proof':False,
            'program_hash':product.get('program_hash'),'context_digest':product.get('context_digest'),
            'criterion_id':'host.code.mathematical-correspondence',
            'evidence_ids':next((v.get('evidence_ids',[]) for v in verdicts
                                 if v.get('criterion_id')=='host.code.mathematical-correspondence'),[])}


def media_review_identity(request, result):
    """Bind every receipt and correction journal to the current host authority."""
    from ...core.review_mode import review_enabled
    return digest_of({'schema_version': 'MediaReviewIdentityV2',
        'request_hash': digest_of(request), 'math_context_digest': result.get('math_context_digest'),
        'approved_reader_document_hash': result.get('approved_reader_document_hash'),
        'generation_identity': result.get('code_generation_identity'),
        'review_dependency_hash': result.get('review_dependency_hash'),
        'review_enabled': review_enabled(), 'resources': result.get('resources') or [],
        'render_profile': result.get('render_profile'), 'spec_hash': result.get('spec_hash'),
        'repair_tickets': result.get('repair_tickets') or [],
        'policy': media_review_policy(request['kind']),
        'display_profiles': list(DEFAULT_DISPLAY_PROFILES)},check=False)


def result_digest(result):
    """State/reason are consequences of validation, never its circular inputs."""
    excluded={'validation','review','state','reason','review_outcome','evidence_only','repair_instructions','cache_hit','media_review','code_attempts','review_history','review_enabled','review_status'}
    value=deepcopy({k:v for k,v in result.items() if k not in excluded})
    for animation in [value.get('animation')]+list((value.get('profile_results') or {}).values()):
        if isinstance(animation,dict):
            for key in ('status','frame_report','review_outcome','review_enabled','review_status'):
                animation.pop(key,None)
            if _is_code_product(result): animation.pop('math_report',None)
    return manifest_digest({'requests':[value]})


def _profiles(profiles, policy):
    values=deepcopy(list(profiles or DEFAULT_DISPLAY_PROFILES))
    host_widths={p['width']:p['content_width'] for p in DEFAULT_DISPLAY_PROFILES}
    ids=[]
    for p in values:
        if (not isinstance(p,dict) or not isinstance(p.get('profile_id'),str)
                or not p['profile_id'] or any(type(p.get(k)) is not int or p[k]<=0 for k in ('width','height','content_width'))
                or not 0<p['content_width']<=p['width']-32
                or p.get('min_font_px',0)<policy['minimum_label_css_px']):
            raise ContractError('invalid target display profile')
        if p['width'] in host_widths and p['content_width']>host_widths[p['width']]:
            raise ContractError('target display profile exceeds published desktop column after scrollbar allowance')
        ids.append(p['profile_id'])
    if len(ids)!=len(set(ids)) or not set(policy['required_viewports'])<={p['width'] for p in values}:
        raise ContractError('media validation requires unique profiles covering the desktop viewport')
    return values


def media_review_items(request, result, policy):
    validate_criteria(request)
    if request.get('criteria_digest')!=digest_of(request['acceptance_criteria']):
        raise ContractError('frozen media criteria digest mismatch')
    rows=deepcopy(request['acceptance_criteria'])+deepcopy(policy['criteria'])
    if _is_code_product(result): rows.extend(code_review_criteria(animation=request.get('kind')=='animation'))
    if request.get('kind')=='animation':
        rows.append(animation_step_caption_criterion())
    for ticket in result.get('repair_tickets') or []:
        if ticket.get('kind')=='evidence_format': continue
        for criterion in ticket.get('criteria') or []:
            if not criterion.get('required',True): continue
            rows.append({'criterion_id':'ticket:'+ticket['ticket_id']+':'+criterion['criterion_id'],
                'version':str(criterion['version']),'kind':'visual','statement':criterion['expected'],
                'evidence_required':['rendered_frame'],'ticket_id':ticket['ticket_id'],
                'frozen_criterion':deepcopy(criterion)})
    ids=[r['criterion_id'] for r in rows]
    if len(ids)!=len(set(ids)): raise ContractError('duplicate media criterion identity')
    return [{**r,'required_evidence_kinds':r['evidence_required']} for r in rows]


def _review_context(report):
    return {key:report[key] for key in ('request_hash','result_hash','criteria_digest',
        'policy_digest','display_profiles_hash','review_items')} | (
        {'review_identity':report['review_identity']} if 'review_identity' in report else {})


def media_evidence_groups(catalog, *, review_context):
    """Declare only complete, current frame/caption groups; never infer a citation."""
    if not isinstance(review_context,dict):
        raise ContractError('evidence groups require the current frozen review context')
    if not any(entry.get('kind')=='rendered_frame' for entry in catalog.values()):
        return {}
    binding=digest_of({'review_context':review_context,'evidence_catalog':catalog}).removeprefix('sha256:')
    groups={}
    for name,kind in (('all_rendered_frames','rendered_frame'),('all_captions','captions')):
        members=sorted(eid for eid,entry in catalog.items() if entry.get('kind')==kind)
        if members:
            groups['group:'+name+':'+binding]={'name':name,'kind':kind,'evidence_ids':members}
    return groups


def validate_verdicts(items, response, catalog, *, evidence_groups=None, review_context=None):
    if review_enabled():
        return _substantive_verdicts(response)
    return {**unreviewed(),'ok':None,'decision':'unverified','verdicts':[],'issues':[],'skipped':True}


def _replay_report_verdicts(report, items, *, require_groups=False):
    """Reproduce persisted normalization for approval and independent failures."""
    catalog=report.get('evidence_catalog') or {}
    if 'evidence_groups' not in report and 'raw_verdicts' not in report:
        if require_groups or report.get('policy_digest')==digest_of(media_review_policy()):
            raise ContractError('current media review requires original verdicts and host groups')
        return validate_verdicts(items,{'verdicts':report.get('verdicts'),
            'problems':report.get('review_problems')},catalog)
    if 'evidence_groups' not in report or 'raw_verdicts' not in report:
        raise ContractError('media group review requires original verdicts and host groups')
    context=_review_context(report)
    if report['evidence_groups']!=media_evidence_groups(catalog,review_context=context):
        raise ContractError('media evidence groups are stale or their complete membership changed')
    checked=validate_verdicts(items,{'verdicts':report['raw_verdicts'],
        'problems':report.get('review_problems')},catalog,
        evidence_groups=report['evidence_groups'],review_context=context)
    if checked['verdicts']!=report.get('verdicts'):
        raise ContractError('media verdicts do not match explicitly selected evidence groups')
    return checked


def actionable_media_failures(report, *, items, include_needs_review=False):
    if review_enabled():
        # Rule 2026-10-16: a needs_review verdict is repairable only when the
        # reviewer gave a concrete fix in `action`; pure uncertainty stays recorded.
        def repairable(row):
            if row.get('status') == 'fail':
                return True
            return (include_needs_review and row.get('status') == 'needs_review'
                    and isinstance(row.get('action'), str) and row['action'].strip() != '')
        return [deepcopy(row) for row in report.get('verdicts', [])
                if isinstance(row, dict) and repairable(row)
                and _verdict_reason(row) and row.get('target_artifact_kind') != 'content']
    return []





def display_runtime(workspace_root=None):
    """Only declared workspace dependencies, PATH or explicit environment overrides."""
    from ...checks.offline import _browser_executable, _browser_node
    from ...core.workspace import open_workspace, Workspace
    workspace=Workspace(Path(workspace_root)) if workspace_root is not None else open_workspace()
    browser=_browser_executable(workspace.root)
    node=_browser_node(workspace.root)
    config=(workspace.config_json('capabilities.json') if (workspace.config/'capabilities.json').is_file() else {}).get('browser_acceptance',{})
    playwright=workspace.path(Path(os.environ.get('AIFS_PLAYWRIGHT_MODULE') or config.get('playwright_module','node_modules/playwright')).expanduser())
    if browser is None or node is None or not playwright.exists():
        raise CapabilityError('target-size media evidence requires Chromium, Node and workspace Playwright (npm ci); use explicit AIFS_BROWSER_NODE/AIFS_PLAYWRIGHT_MODULE overrides if needed')
    return browser,node,playwright


def capture_display(path, *, profiles, out_dir, workspace_root=None):
    """Real Chromium DOM measurements and screenshots; never a synthetic pass."""
    path=Path(path);out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
    browser,node,playwright=display_runtime(workspace_root)
    from ..render.display_policy import reader_display_css, reader_display_policy
    from ...pipeline.stage_io import _repo_root
    job={'profiles':profiles,'out_dir':str(out_dir.resolve()),
         'display_policy_css':reader_display_css(), 'display_policy':reader_display_policy(),
         'media_surface_css':(_repo_root()/'blocks/render/assets/media-surface.css').read_text(encoding='utf-8')}
    if path.suffix.lower()=='.svg': job['svg']=_safe_svg(path)
    else:
        from PIL import Image
        with Image.open(path) as img: img.verify()
        job.update(image=base64.b64encode(path.read_bytes()).decode('ascii'),mime='image/png' if path.suffix.lower()=='.png' else 'image/jpeg')
    jobpath=out_dir/'probe-input.json';jobpath.write_text(json.dumps(job),encoding='utf-8')
    # 修改计划 D5：长 TMPDIR 会让 Chromium 的 profile/socket 路径超长而 SIGTRAP。
    # 用短临时目录作 TMPDIR（Playwright 的 profile 目录也落在这里）；
    # 完整 stderr 留成文件，报错只带末尾摘要与文件路径；超时同样记为截图环境失败。
    import tempfile
    stderr_path=out_dir/'probe-stderr.log'
    with tempfile.TemporaryDirectory(prefix='aifs-',dir='/tmp' if Path('/tmp').is_dir() else None) as scratch:
        env={**os.environ,'TMPDIR':scratch}
        try:
            proc=subprocess.run([str(node),str(Path(__file__).with_name('display_probe.cjs')),str(playwright),str(browser),str(jobpath)],
                                capture_output=True,text=True,timeout=60,env=env)
        except subprocess.TimeoutExpired as exc:
            stderr=exc.stderr.decode('utf-8','replace') if isinstance(exc.stderr,bytes) else (exc.stderr or '')
            stderr_path.write_text(stderr,encoding='utf-8')
            raise CapabilityError(f'target-size media browser timed out after {exc.timeout}s; stderr: {stderr_path}') from exc
    stderr_path.write_text(proc.stderr or '',encoding='utf-8')
    if proc.returncode:
        raise CapabilityError('target-size media browser failed: '+(proc.stderr or '')[-1500:]+'; full stderr: '+str(stderr_path))
    values=json.loads(proc.stdout)
    for row in values: row['image_hash']=digest_file(row['image_path'])
    return values


def capture_preflight(out_dir, *, workspace_root=None):
    """修改计划 D5：买候选前先用宿主自带的小图试拍一次；失败抛 CapabilityError。"""
    from PIL import Image
    out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
    sample=out_dir/'capture-preflight.png'
    Image.new('RGB',(320,200),'white').save(sample)
    from .review_policy import DEFAULT_DISPLAY_PROFILES
    return capture_display(sample,profiles=list(DEFAULT_DISPLAY_PROFILES)[:1],out_dir=out_dir/'display',
                           workspace_root=workspace_root)


def _verdict_reason(row):
    return next((row[key] for key in ('reason', 'why', 'problem')
                 if isinstance(row.get(key), str) and row[key].strip()), '')


def _substantive_verdicts(response):
    """Read semantic conclusions without binding their wording to host IDs."""
    from ..content.generation_corrections import LocalCorrectionRequired
    rows = response.get('verdicts') if isinstance(response, dict) else None
    problems = response.get('problems', []) if isinstance(response, dict) else []
    problem_rows = [p for p in problems if isinstance(p, dict) and _verdict_reason(p)] if isinstance(problems, list) else []
    usable = [r for r in rows if isinstance(r, dict) and r.get('status') in
              ('pass', 'fail', 'needs_review', 'unknown')] if isinstance(rows, list) else []
    if not usable and not problem_rows:
        raise LocalCorrectionRequired('审核答复缺可理解的实质结论', kind='schema', allowed_paths=['/'],
            errors=[{'path': '/verdicts', 'code': 'review_response',
                     'fix': '返回 verdicts 数组，每项写 status=pass/fail/needs_review 和 reason；'
                            '明确问题写出画面位置、原因和修改要求，不改判词为通过。'}])
    # A discovered prose error belongs to the lesson repair route. It cannot
    # turn an otherwise correct image into a known visual error.
    media_rows = [r for r in usable if r.get('target_artifact_kind') != 'content']
    media_problems = [p for p in problems if isinstance(p, dict) and
                      p.get('target_artifact_kind') != 'content'] if isinstance(problems, list) else []
    issues = []
    for row in media_rows:
        if row['status'] != 'pass':
            reason = _verdict_reason(row)
            issues.append({'code': 'MEDIA_CRITERION_UNRESOLVED', 'stage': 'figures',
                           'owner': 'visual_planner', 'message': reason or '审核未说明可理解的具体问题。'})
    # Preserve partial responses and expose their uncertainty, never discard a
    # concrete failure because another row has an unfamiliar shape.
    if isinstance(rows, list) and len(usable) != len(rows):
        issues.append({'code': 'MEDIA_REVIEW_UNKNOWN', 'message': '部分审核答复无法理解，原判词已保留。'})
    for problem in media_problems:
        if problem.get('status') != 'pass':
            issues.append({'code': 'MEDIA_CRITERION_UNRESOLVED',
                           'message': _verdict_reason(problem) or '审核提出待处理问题。'})
    if not media_rows and not media_problems:
        issues.append({'code': 'MEDIA_REVIEW_UNKNOWN', 'message': '审核仅指出正文问题，未给出媒体本身的结论。'})
    definite = any(r['status'] == 'fail' and _verdict_reason(r) for r in media_rows)
    definite = definite or any(p.get('status') not in ('unknown','needs_review','pass') and _verdict_reason(p)
                               for p in media_problems)
    status = 'known_error' if definite else 'unverified' if issues else 'verified'
    return {'ok': not issues, 'decision': 'needs_review' if issues else 'accepted',
            'verdicts': deepcopy(usable), 'raw_verdicts': deepcopy(rows), 'issues': issues,
            'review_problems': deepcopy(problems if isinstance(problems,list) else []), 'review_outcome': {
                'status': status, 'reasons': [i['message'] for i in issues],
                'review_enabled': True, 'review_status': 'completed'}}


def _substantive_targets(request, result, base, workspace_root):
    """Observe final bytes; animation samples never claim complete video coverage."""
    files = [(r, _safe_file(base, r)) for r in result.get('resources', [])]
    if request.get('kind') != 'animation':
        primary = next(((r, p) for r, p in files if r.get('kind') in ('svg', 'image')), None)
        if primary is None:
            raise ContractError('缺可显示的实际图片')
        return [primary], []
    from .code_runtime import _video, _frame, default_services
    from .presentation_policy import RENDER_PROFILES
    import math
    video = next(((r, p) for r, p in files if r.get('kind') == 'mp4'), None)
    if video is None:
        raise ContractError('缺实际 MP4 动画')
    resource, path = video
    services = default_services(workspace_root=workspace_root)
    info, seconds, count = _video(path, services=services, quality=RENDER_PROFILES['final'])
    stream = next(s for s in info['streams'] if s.get('codec_type') == 'video')
    numerator, denominator = stream['r_frame_rate'].split('/')
    fps = float(numerator) / float(denominator)
    end = max(0., seconds - 1 / fps)
    steps = (result.get('animation') or {}).get('steps', result.get('steps', []))
    moments = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict):
            continue
        start, stop = step.get('start'), step.get('end')
        if (type(start) in (float, int) and type(stop) in (float, int)
                and math.isfinite(start) and math.isfinite(stop)
                and 0 <= start < seconds and start < stop <= seconds + .002):
            # Use the actual media_step clock, not uniform or transition samples.
            # A tiny renderer-clock tail must not silently discard the last step.
            at = min(end, max(start, min(stop, seconds) - 1 / fps))
            moments.append({**{key: deepcopy(step[key]) for key in
                ('step_id', 'caption', 'observation', 'expected_change') if key in step},
                'timestamp': math.floor((at + 1e-9) * 1000) / 1000})
    limited = not moments
    if limited:
        # Old/malformed optional timing does not create a new rejection gate.
        # This final image is explicitly limited evidence, not a full step review.
        moments = [{'timestamp': math.floor((end + 1e-9) * 1000) / 1000}]
    moments.sort(key=lambda item: item['timestamp'])
    targets = []
    for index, moment in enumerate(moments):
        sample = base / '.validation' / 'video-samples' / f'{index:03d}.png'
        _frame(path, sample, moment['timestamp'], services.ffmpeg)
        targets.append(({'relative_path': resource['relative_path'], 'sha256': digest_file(path),
                         **moment}, sample))
    return targets, [{'name': 'animation.actual_samples', 'ok': True,
                      'detail': ('最终视频已解码；无可用分步时点，仅查看实际末帧，不能代表必要中间状态或全程。'
                                 if limited else '最终视频已解码；仅取已记录讲解步骤结束前的画面，不取均匀或起中末样本；时点本身不证明画面稳定，也不证明全程运动或字幕同步。'),
                      'evidence': {'duration_seconds': seconds, 'decoded_frames': count,
                                   'sample_times_seconds': [m['timestamp'] for m in moments]}}]


def _substantive_image_label(request, resource, frame_id):
    """Readable text immediately beside its matching evidence image."""
    if request.get('kind') != 'animation':
        return f"{frame_id}｜电脑显示的静态成品｜{request.get('caption') or request.get('request_id', '')}"
    at = resource.get('timestamp')
    time_label = f'{at:.3f} s' if isinstance(at, (float, int)) else '时间未提供'
    if not resource.get('step_id'):
        return f'{frame_id}｜电脑显示｜{time_label}｜无可用分步时点，仅核对此实际画面，不代表中间步骤或全程。'
    meaning = '；'.join(str(resource[key]) for key in ('caption', 'observation', 'expected_change')
                        if resource.get(key)) or '未提供步骤含义，只按所见画面核对。'
    return f"{frame_id}｜电脑显示｜步骤 {resource['step_id']}｜{time_label}｜步骤结束前画面；讲解含义：{meaning}"


def _validate_substantive_media(request, result, *, content, client, workspace_root):
    from ..content.generation_corrections import run_local_generation, _accepts_protocol_errors
    from ...core.prompt_assets import compose_prompt_assets
    from ...pipeline.services import reraise_control_error
    from ...core.jsonio import write_json_atomic
    base = Path(result.get('source_dir') or '').resolve()
    report = {'schema_version': 'MediaValidationV2', 'request_id': request.get('request_id'),
              'result_hash': result_digest(result), 'review_identity': media_review_identity(request, result), 'review_enabled': True,
              'display_profiles': deepcopy(list(DEFAULT_DISPLAY_PROFILES)),
              'evidence_catalog': {}, 'technical_checks': [], 'verdicts': [], 'raw_verdicts': [],
              'review_problems': [], 'issues': [], 'warnings': [], 'review_failure': {},
              'ok': None, 'decision': 'needs_review'}
    phase='resources'
    journal=None
    try:
        targets, checks = _substantive_targets(request, result, base, workspace_root)
        report['technical_checks'] = checks
        if request.get('kind') == 'animation':
            # Existing subtitle files are evidence, not required metadata. Read
            # their actual bytes rather than substituting storyboard captions.
            for index, resource in enumerate(result.get('resources', [])):
                if resource.get('kind') not in ('captions', 'transcript'):
                    continue
                path = _safe_file(base, resource)
                report['evidence_catalog']['captions:' + str(index)] = {
                    'kind': 'captions', 'caption_form': resource['kind'],
                    'text': path.read_text(encoding='utf-8', errors='replace'),
                    'path': str(path), 'sha256': resource['sha256']}
        images, image_labels = [], []
        phase='capture'
        for index, (resource, path) in enumerate(targets):
            for capture in capture_display(path, profiles=report['display_profiles'],
                    out_dir=base/'.validation'/f'balanced-display-{index}', workspace_root=workspace_root):
                image_path = capture['image_path']
                images.append(image_path)
                frame_id = 'frame:' + str(len(images))
                label = _substantive_image_label(request, resource, frame_id)
                image_labels.append(label)
                report['evidence_catalog'][frame_id] = {
                    **capture, 'kind': 'rendered_frame', 'path': image_path,
                    'sha256': capture['image_hash'], 'image_label': label,
                    'source_path': resource['relative_path'], 'source_time_seconds': resource.get('timestamp')}
        if not images:
            raise ContractError('没有可交给审核员的实际画面')
        phase='review'
        if client is None:
            raise CapabilityError('成品审核缺模型传输能力')
        from ...providers.capabilities import require_image_input
        require_image_input(client.chat_json)
        payload = {'role_task': 'media_substantive_review', 'review_identity': report['review_identity'],
                   'request': deepcopy(request), 'content': deepcopy(content),
                   'display_profiles': report['display_profiles'],
                   'evidence_catalog': report['evidence_catalog'], 'technical_checks': checks}
        if request.get('kind') == 'animation':
            steps = (result.get('animation') or {}).get('steps', result.get('steps'))
            if steps is not None:
                payload['animation'] = {'steps': deepcopy(steps)}
        messages = [{'role': 'system', 'content': compose_prompt_assets('media/review-balanced.md').text},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False),
                     'image_labels': image_labels}]
        journal = base / '.validation' / ('review-corrections-' + digest_of(messages)[7:23] + '.json')
        # Reuse the existing finite correction journal, including the original
        # response. Gateway omits images only for explicit syntax-only repairs.
        class ImageReviewClient:
            def chat_json(self, messages, **kwargs):
                for option in ('protocol_errors', 'syntax_repair'):
                    if not _accepts_protocol_errors(client, option):
                        kwargs.pop(option, None)
                return client.chat_json(messages, images=images, **kwargs)
        def remember(raw):
            report['raw_verdicts'] = deepcopy(raw.get('verdicts')) if isinstance(raw, dict) else deepcopy(raw)
        checked = run_local_generation(messages, ImageReviewClient(), _substantive_verdicts,
            tag='media-validation:' + request['request_id'],
            correction_tag='media-review-format:' + request['request_id'], max_corrections=2,
            correction_journal=journal, response_sink=remember, correction_guard=False)
        report.update(checked)
    except Exception as exc:
        reraise_control_error(exc)
        from ...providers.review_failures import classify_review_failure
        report['review_failure'] = {'kind': classify_review_failure(exc) if phase=='review' else phase,
                                    'reason': type(exc).__name__ + ': ' + str(exc)}
        code='MEDIA_RESOURCE_INVALID' if phase=='resources' else 'MEDIA_CAPTURE_FAILED' if phase=='capture' else 'MEDIA_CALL_FAILED'
        report['issues'].append({'code': code, 'message': report['review_failure']['reason']})
        if phase=='resources':
            report.update(ok=False,decision='blocked')
        if phase=='capture':
            # 修改计划 D5：截图环境失败不是画错，不触发重画；恢复时只补截图与审核。
            report.update(ok=False,decision='blocked',capture_failed=True)
        if journal is not None and journal.is_file():
            from ...core.jsonio import read_json_soft
            attempts=(read_json_soft(journal) or {}).get('attempts',[])
            if attempts and 'response' in attempts[-1]:
                raw=attempts[-1]['response']
                report['raw_verdicts']=deepcopy(raw.get('verdicts')) if isinstance(raw,dict) else deepcopy(raw)
        report['review_outcome'] = {'status': 'unverified', 'reasons': [i['message'] for i in report['issues']],
                                    'review_enabled': True, 'review_status': 'incomplete'}
    write_json_atomic(base / '.validation' / 'substantive-review.json', report)
    return report


def validate_media(request,result,*,policy=None,display_profiles=None,client=None,workspace_root=None,content=None):
    if review_enabled():
        return _validate_substantive_media(request, result, content=content, client=client, workspace_root=workspace_root)
    return {**unreviewed(),'ok':None,'decision':'unverified','verdicts':[],'issues':[],
            'review_problems':[],'skipped':True}


def verify_frame_pixels(video,frame,at,out_dir):
    """Re-extract registered checkpoints; a separate PNG is not proof of video pixels."""
    from PIL import Image,ImageChops
    out_dir=Path(out_dir);out_dir.mkdir(parents=True,exist_ok=True)
    target=out_dir/(Path(frame).stem+'.png')
    try:
        proc=subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-threads','1','-filter_threads','1',
            '-ss',f'{at:.3f}','-i',str(video),'-frames:v','1','-update','1',str(target)],capture_output=True,timeout=60)
    except (OSError,subprocess.TimeoutExpired) as exc: raise CapabilityError('实际帧解码能力失败：'+str(exc)) from exc
    same=False
    if proc.returncode==0 and target.is_file():
        with Image.open(frame) as a,Image.open(target) as b:
            same=a.size==b.size and ImageChops.difference(a.convert('RGB'),b.convert('RGB')).getbbox() is None
    return {'name':'animation.frame_source','status':'accepted' if same else 'failed','ok':same,
        'evidence':{'at_seconds':at,'video_sha256':digest_file(video),'frame_sha256':digest_file(frame),
                    'decoded_sha256':digest_file(target) if target.is_file() else None}}


def _check_step_captions(steps,path,issue):
    from ...checks.offline import parse_webvtt_cues
    try: cues=parse_webvtt_cues(path.read_text(encoding='utf-8'))
    except (ValueError,UnicodeDecodeError) as exc: issue('MEDIA_CAPTIONS',str(exc));return
    if len(cues)!=len(steps): issue('MEDIA_CAPTIONS','字幕和步骤数量不一致');return
    for step,cue in zip(steps,cues):
        if (cue['id']!=step.get('step_id') or abs(cue['start']-step.get('start',-1))>.002
                or abs(cue['end']-step.get('end',-1))>.002 or cue['text']!=step.get('caption')):
            issue('MEDIA_CAPTIONS','字幕ID/时段/文本未精确对应步骤 '+str(step.get('step_id')))


def validate_media_report(request, result, report, *, policy=None, display_profiles=None):
    if not review_enabled():
        return None
    if (not isinstance(report, dict)
            or report.get('review_identity') != media_review_identity(request, result)
            or report.get('result_hash') != result_digest(result)):
        raise ContractError('成品审核记录与当前请求或资源不一致')
    return report
