"""Bounded code generation, isolated rendering and final-pixel review."""
from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path

from ...contracts.review import REVIEW_STATUSES, review_result
from ...core.digest import digest_of, digest_text
from ...core.jsonio import read_json, write_json_atomic
from ...core.resource_files import relocated_source_dir, verified_resource_file
from ...core.review_mode import review_enabled, unreviewed
from ...errors import CapabilityError, ContractError
from ...pipeline.services import reraise_control_error
from .math_context import ApprovedMathContext


def _bound_row(request, content, approval, context):
    return {'request_id':request['request_id'],'kind':request['kind'],
        'request':deepcopy(request),'request_hash':digest_of(request),
        'criteria_digest':request.get('criteria_digest'),'math_context_digest':context.digest,
        'approved_reader_document_hash':approval.get('reader_document_hash'),
        'approved_dependencies':[],'resources':[],'state':'failed','reason':''}


def _render_row(base, program, rendered, profile):
    row=deepcopy(base)
    row.update(candidate_spec=deepcopy(program),spec_hash=digest_of(program),
        source_dir=rendered.get('source_dir',''),resources=rendered.get('resources',[]),
        render_profile=profile,state='rendered',reason=rendered.get('reason',''))
    row['code_product']={'schema_version':'GeneratedMediaProductV1',
        'program_hash':digest_of(program),'code_hash':digest_text(program['code']),
        'context_digest':row['math_context_digest'],'backend':program.get('backend','manim'),
        'input_binding_status':'not_run',
        'mathematical_status':'not_run',
        'object_bindings':deepcopy(program.get('object_bindings',[])),'steps':deepcopy(program.get('steps',[]))}
    if row['kind']=='animation':
        row['animation']={'schema_version':'1.0','request_id':row['request_id'],
            'status':'needs_review','spec_hash':row['spec_hash'],
            'compiler_hash':rendered['compiler_hash'],'environment_hash':rendered['environment_hash'],
            'resources':deepcopy(row['resources']),'steps':rendered['steps'],
            'math_report':{'status':'needs_review','basis':'approved_inputs_only'},
            'frame_report':None,'technical_report':rendered['technical_report'],
            'source_binding':{'context_digest':row['math_context_digest'],
                'object_bindings':deepcopy(program.get('object_bindings',[]))}}
    else:
        primary=next((r for r in row['resources'] if r['kind']=='svg'),None)
        raster=next((r for r in row['resources'] if r['kind']=='image'),None)
        if not raster: raise ContractError('代码绘图缺实际 PNG')
        identity='FIG-'+row['request_id']
        row.update(figure_id=identity,name=identity,svg=primary['relative_path'] if primary else None,
            screenshot=raster['relative_path'],image=raster['relative_path'] if not primary else None)
        row['entry']={'id':identity,'name':identity,'title':row['request'].get('caption',''),
            'svg':'figures/'+primary['relative_path'] if primary else None,
            'file':'figures/'+raster['relative_path'] if not primary else None,
            'request_id':row['request_id'],'concepts':[],'checks':{'code_rendered':True}}
    return row


def _attempt_directory(out_dir, identity, index):
    """The slot belongs to this executor, never to an absolute path in history."""
    path=out_dir/('generation-'+identity[7:23])/f'attempt-{index:02d}'
    if not path.resolve().is_relative_to(out_dir):
        raise ContractError('media attempt directory escapes current output')
    return path


def _apply_review(row, report):
    from .evidence_digest import validation_digest

    summary = {**report['review_outcome'], 'rounds': max(0, len(row.get('code_attempts', [])) - 1)}
    row.update(validation=report, review_outcome=summary, review_enabled=True,
               state={'pass': 'fulfilled', 'warn': 'fulfilled', 'fail': 'failed', 'skipped': 'needs_review'}[summary['status']],
               reason='；'.join(issue['message'] for issue in summary['issues']))
    receipt_hash = validation_digest(report)
    receipt_path = Path(row['source_dir']) / '.validation' / 'review-history' / (receipt_hash[7:] + '.json')
    write_json_atomic(receipt_path, report)
    row.setdefault('review_history', []).append({'report_hash': receipt_hash, 'path': str(receipt_path)})
    if row.get('animation'):
        row['animation'].update(status=row['state'], math_report=None, frame_report=None, review_outcome=summary)


def _review_candidate(request, row, *, reviewer, workspace_root, content):
    from .validation import validate_media

    if review_enabled():
        _apply_review(row, validate_media(request, row, client=reviewer, workspace_root=workspace_root, content=content))
    else:
        summary = {**unreviewed(), 'rounds': max(0, len(row['code_attempts']) - 1)}
        row.update(state='fulfilled', review_outcome=summary, review_enabled=False)
        row.pop('validation', None)
        if row.get('animation'):
            row['animation'].update(status='fulfilled', math_report=None, frame_report=None, review_outcome=summary)


def _failed(row, reason, *, state='failed'):
    rounds = max(0, len(row['code_attempts']) - 1)
    row.update(state=state, reason=reason, review_outcome=review_result('fail', [{'message': reason}], rounds=rounds))


def _render_program(row, program, *, directory, context, workspace_root, cancel):
    from .code_runtime import render_generated_code

    rendered = render_generated_code(program, context=context.generation_input, out_dir=directory / 'final',
        workspace_root=workspace_root, profile='final', cancel=cancel)
    write_json_atomic(directory / 'final-runtime.json', rendered)
    if rendered.get('status') == 'blocked':
        raise CapabilityError(rendered.get('reason') or 'code worker unavailable')
    if rendered.get('status') not in ('ok', 'rendered', 'needs_review', 'fulfilled') or not rendered.get('resources'):
        raise ContractError(rendered.get('reason') or '代码运行没有可验证媒体资源')
    for resource in rendered['resources']:
        verified_resource_file(rendered['source_dir'], resource)
    return _render_row(row, program, rendered, 'final')


def _feedback(row):
    summary = row.get('review_outcome') or {}
    return {'issues': summary.get('issues', []), 'problem': row.get('reason', ''),
            'invalid_candidate_json': row.get('invalid_candidate_json')}


def execute_code(request, *, content, approval, out_dir, client, reviewer,
                 workspace_root=None, cancel=None, previous=None, dependencies=None, max_rounds=2,
                 evidence_only=False):
    """Each candidate consumes one slot. Restore existing code and review in the same slot."""
    from .code_contracts import BACKENDS, validate_media_code
    from .code_generation import generate_media_code
    from .code_runtime import preflight_generated_code
    from .media_context import generation_request
    from .validation import media_review_identity, validate_media_report
    from ...pipeline.network_gate import NetworkPaused

    context = ApprovedMathContext.from_content_binding(content, approval, request)
    base = {**_bound_row(request, content, approval, context), **deepcopy(dependencies or {})}
    identity = digest_of({'generation_input': context.generation_digest,
        'generation_dependency_hash': base.get('generation_dependency_hash'), 'contract': 'MediaGenerationInputV2'})
    out_dir = Path(out_dir).resolve()
    path = out_dir / 'result.json'
    out_dir.mkdir(parents=True, exist_ok=True)
    persisted = read_json(path) if path.exists() else None
    if path.exists() and not isinstance(persisted, dict):
        raise ContractError('媒体 result.json 损坏，无法恢复尝试次数')
    # A worker receipt can be newer than the stage manifest after interruption.
    candidates = [candidate for candidate in (persisted, previous) if candidate]
    previous = max(candidates, key=lambda candidate: (
        candidate.get('code_generation_identity') == identity,
        candidate.get('request_hash') == base['request_hash'],
        len(candidate.get('code_attempts', []))), default={})
    same = previous.get('code_generation_identity') == identity
    # A profile change invalidates generated bytes, but cannot buy a fresh attempt budget.
    old_request = generation_request(previous.get('request') or {})
    current_request = generation_request(request)
    old_request.pop('learner_profile', None)
    current_request.pop('learner_profile', None)
    same_request = old_request == current_request
    history = deepcopy(previous.get('code_attempts', [])) if same or same_request else []
    saved_review = previous.get('validation') or {}
    pending = bool(previous.get('resources') and (
        (not previous.get('review_outcome') and not saved_review) or saved_review.get('review_failure')))
    if review_enabled() and pending and (not same or
            previous.get('review_dependency_hash') != base.get('review_dependency_hash')):
        raise CapabilityError('待补审资源的制作或审核身份已变化，保留原尝试记录')
    base.update(code_generation_identity=identity, code_attempts=history,
                review_history=deepcopy(previous.get('review_history', [])) if same else [])

    row = deepcopy(previous) if same else deepcopy(base)
    program = row.get('candidate_spec')
    intact = False
    if same and row.get('resources'):
        source_dir = relocated_source_dir(row['source_dir'], row['resources'])
        try:
            for resource in row['resources']:
                verified_resource_file(source_dir, resource)
        except (ContractError, OSError):
            pass
        else:
            row.update({key: value for key, value in base.items() if key not in ('state', 'reason', 'resources')})
            row['source_dir'] = str(source_dir)
            row['code_product']['context_digest'] = context.digest
            if row.get('animation'):
                row['animation']['source_binding']['context_digest'] = context.digest
            intact = True
    if intact:
        old = row.get('validation') or {}
        summary = row.get('review_outcome') or {}
        try:
            if (not review_enabled() or summary.get('status') not in REVIEW_STATUSES
                    or old.get('review_failure') or old.get('review_identity') != media_review_identity(request, row)):
                raise ContractError('当前画面待审核')
            validate_media_report(request, row, old)
            receipt = row['review_history'][-1]
            from .evidence_digest import validation_digest
            if (receipt['report_hash'] != validation_digest(old)
                    or read_json(relocated_source_dir(receipt['path'])) != old
                    or old['review_outcome']['status'] != summary['status']):
                raise ContractError('审核记录与当前成品摘要不一致')
        except (ContractError, OSError, ValueError, KeyError, IndexError):
            _review_candidate(request, row, reviewer=reviewer, workspace_root=workspace_root, content=content)
            write_json_atomic(path, row)
    elif same and program and (row.get('resources') or row.get('state') == 'rendering'):
        # Recreate missing bytes or finish an interrupted render from the exact frozen code.
        program = validate_media_code(program, request, content)
        if row.get('spec_hash') != digest_of(program):
            raise ContractError('既有媒体代码摘要不匹配')
        directory = _attempt_directory(out_dir, identity, len(history)) / 'restored'
        try:
            row = _render_program({**base, 'review_history': row.get('review_history', [])}, program,
                directory=directory, context=context, workspace_root=workspace_root, cancel=cancel)
            write_json_atomic(path, row)
            _review_candidate(request, row, reviewer=reviewer, workspace_root=workspace_root, content=content)
        except (ContractError, CapabilityError) as exc:
            row = {**base, 'candidate_spec': program, 'spec_hash': digest_of(program)}
            _failed(row, str(exc), state='blocked' if isinstance(exc, CapabilityError) else 'failed')
        write_json_atomic(path, row)
    elif evidence_only:
        raise ContractError('补审需要相同制作身份和实际资源')

    summary = row.get('review_outcome') or {}
    if (row.get('state') == 'fulfilled' or summary.get('status') == 'skipped'
            or any(issue.get('target_artifact_kind') == 'content' for issue in summary.get('issues', []))
            or (same and history and history[-1].get('generation_stopped'))):
        return row
    if same and history and history[-1].get('state') == 'network_paused' and not intact:
        history.pop()  # The journal can resend this same unanswered reservation.
    max_attempts = max_rounds + 1
    if len(history) >= max_attempts:
        if summary.get('status') != 'fail':
            _failed(row, row.get('reason') or '媒体制作尝试次数已用完')
        write_json_atomic(path, row)
        return row
    try:
        preflight = preflight_generated_code(BACKENDS[request['kind']], kind=request['kind'],
            workspace_root=workspace_root, cancel=cancel)
        write_json_atomic(out_dir / 'preflight.json', preflight)
    except CapabilityError as exc:
        write_json_atomic(out_dir / 'preflight.json', {**getattr(exc, 'report', {}), 'ok': False, 'reason': str(exc)})
        _failed(row, '媒体运行环境预检失败：' + str(exc), state='blocked')
        write_json_atomic(path, row)
        return row

    last_rendered = deepcopy(row) if row.get('resources') else None
    for attempt in range(len(history), max_attempts):
        if cancel is not None:
            cancel.checkpoint()
        index = attempt + 1
        directory = _attempt_directory(out_dir, identity, index)
        directory.mkdir(parents=True, exist_ok=True)
        feedback = _feedback(row) if attempt else None
        receipt = {'index': index, 'state': 'started', 'directory': str(directory)}
        history.append(receipt)
        row = {**deepcopy(base), 'code_attempts': history}
        write_json_atomic(path, row)  # Reserve the slot before any paid work.
        try:
            program = generate_media_code(request, content=content, approval=approval, client=client,
                previous=program, feedback=feedback, correction_journal=directory / 'code-corrections.json')
            write_json_atomic(directory / 'program.json', program)
            row.update(candidate_spec=program, spec_hash=digest_of(program), state='rendering')
            write_json_atomic(path, row)
            row = _render_program(row, program, directory=directory, context=context,
                workspace_root=workspace_root, cancel=cancel)
            write_json_atomic(path, row)  # A cancelled review still has current bytes to review on resume.
            _review_candidate(request, row, reviewer=reviewer, workspace_root=workspace_root, content=content)
            base['review_history'] = row.get('review_history', [])
            last_rendered = deepcopy(row)
        except Exception as exc:
            if isinstance(exc, NetworkPaused):
                receipt.update(state='network_paused', reason=str(exc))
            reraise_control_error(exc)
            if getattr(exc, 'candidate', None) is not None:
                row['invalid_candidate_json'] = json.dumps(exc.candidate, ensure_ascii=False)
            _failed(row, f'{type(exc).__name__}: {exc}', state='blocked' if isinstance(exc, CapabilityError) else 'failed')
            receipt['generation_stopped'] = getattr(exc, 'generation_stopped', False)
        finally:
            if receipt['state'] != 'network_paused':
                receipt.update(state=row['state'], reason=row.get('reason', ''))
            row['code_attempts'] = history
            write_json_atomic(directory / 'attempt.json', receipt)
            write_json_atomic(path, row)
        summary = row['review_outcome']
        if (summary['status'] != 'fail' or row['state'] == 'blocked' or receipt.get('generation_stopped')
                or any(issue.get('target_artifact_kind') == 'content' for issue in summary['issues'])):
            break

    if last_rendered and not row.get('resources'):
        failed = row['review_outcome']
        row = {**last_rendered, 'code_attempts': history}
        summary = row['review_outcome']
        summary['rounds'] = failed['rounds']
        summary['issues'].extend(failed['issues'])
        row.update(state='failed', reason='；'.join(issue['message'] for issue in summary['issues']))
        write_json_atomic(path, row)
    return row
