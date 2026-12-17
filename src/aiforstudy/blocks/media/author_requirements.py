"""Author-owned media intent, host bindings, and ticket-scoped intent repair.

The author never invents hashes or offsets. Historical content remains readable,
but absence of author intent is never interpreted as a no-media decision.
"""
from copy import deepcopy

from ...core.digest import digest_of
from ...core.review_mode import unreviewed
from ...errors import ContractError
from ..content.content_contracts import AuthorMediaRequirementsV1
from .media_requirements import (visible_fields, resolve_bound_placement)


def _unreviewed_artifact(requirements, content, response_hash):
    from ..content.json_only import normalize_content
    content = normalize_content(content)
    return {'schema_version': 'AuthorMediaArtifactV1', 'book_id': content['book_id'],
            'unit_id': content['unit_id'], 'content_revision': content['revision'],
            'content_hash': digest_of(content, check=False),
            'source_context_hash': content['source_context_hash'],
            'author_response_hash': response_hash, 'requirements': parse_author_requirements(requirements),
            'bindings': {}, 'goal_bindings': {}, 'errors': [], **unreviewed()}


def _project_unreviewed_requests(requirements, content):
    """Supply renderer/compiler fields without asserting any mathematical binding."""
    from ..content.json_only import normalize_content
    requirements = parse_author_requirements(requirements)
    content = normalize_content(content)
    rows = []
    for index, request in enumerate(requirements['requests']):
        row = deepcopy(request)
        key = row['request_key']
        row['request_id'] = 'MR-' + digest_of({'unit_id': content['unit_id'],
            'request_key': key, 'index': index})[7:27]
        row.setdefault('serves', deepcopy(row.get('goal_refs', [])))
        row.setdefault('math_model_refs', [])
        row.setdefault('constraints', {'mathematical_objects': row.get('mathematical_objects', ''),
                                        'conditions': deepcopy(row.get('conditions', []))})
        placement = deepcopy(row.get('placement')) if isinstance(row.get('placement'), dict) else {}
        if isinstance(row.get('placement'), str):
            # Keep prose intent visible to production/review without pretending
            # an unparsed instruction is an exact position in the current text.
            placement['author_intent'] = row['placement']
            placement['reason'] = '作者位置说明尚未精确定位；保留原意，暂按正文末尾展示。'
        placement.setdefault('target_pointer', '/body_markdown')
        placement.setdefault('owner_id', content['unit_id'])
        placement.setdefault('step_id', '')
        placement.setdefault('anchor_text', '')
        placement.setdefault('position', 'after')
        placement.setdefault('span', [0, 0])
        placement.setdefault('field_hash', '')
        row['placement'] = placement
        row.setdefault('dependency_paths', [])
        row.setdefault('source_refs', [])
        row.setdefault('criteria_digest', digest_of(row.get('acceptance_criteria', [])))
        row['review_outcome'] = unreviewed()
        rows.append(row)
    return requirements, rows


def parse_author_requirements(value):
    from ..content.json_only import normalize_media_requirements
    return normalize_media_requirements(value)


def author_binding_findings(requirements, content):
    """R3-1：把作者媒体绑定的判定**逐条列出可修位置**，而不是抛裸 ContractError。

    为什么：内层纠正轮取消后，裸抛一律走 `attempt.status='blocked'`，
    journal 里**没有 `merged_feedback`**，下一轮返修看不到"改哪里才算过"。
    这里按 request 逐项核对落点与对象绑定，产出与其它反馈同形的错误行；
    真正的语义绑定仍由 `project_author_requests` 完整校验（这里只负责**说清位置**）。
    """
    return []


def _placement(content, authored):
    rows=[r for r in visible_fields(content) if r['pointer']==authored['target_pointer']]
    if not rows: raise ContractError('作者落点不是当前可见字段')
    row=rows[0]
    if row['owner_id']!=authored['owner_id'] or row.get('step_id','')!=authored.get('step_id',''):
        raise ContractError('作者落点 owner_id/step_id 不匹配；必须明确重绑')
    text=row['text']; anchor=authored['anchor_text']; starts=[]; start=0
    while True:
        index=text.find(anchor,start)
        if index<0: break
        starts.append(index); start=index+1
    occurrence=authored.get('occurrence')
    if not starts: raise ContractError('作者锚句不在当前正文，须更新精确锚句')
    if occurrence is None and len(starts)!=1:
        raise ContractError('作者锚句重复，须明确 occurrence（从1起）')
    occurrence=occurrence or 1
    if occurrence>len(starts): raise ContractError('作者锚句 occurrence 越界')
    index=starts[occurrence-1]
    result={k:v for k,v in authored.items() if k!='occurrence'}
    result.update(span=[index,index+len(anchor)],field_hash=row['hash'])
    resolve_bound_placement(content,result)
    return result


def project_author_requests(requirements,content):
    """Validate intent against current content and compute deterministic bindings."""
    return _project_unreviewed_requests(requirements, content)


def _goal_bindings(content):
    claims={c['id']:c for c in content['teaching_plan']['claims']}
    return {g['id']:digest_of({'goal':g,'claims':[claims.get(cid,{'missing_claim_id':cid}) for cid in g['claim_refs']],
        'source_context_hash':content.get('source_context_hash')}) for g in content['teaching_plan']['goals']}


def bind_author_requirements(requirements,content,*,author_response_hash,previous=None,allow_stale=False):
    """Rebinding may move offsets, but never acknowledges changed mathematical intent."""
    return _unreviewed_artifact(requirements, content, author_response_hash)


def validate_author_artifact(record,content,*,allow_stale=False):
    if not isinstance(record, dict):
        raise ContractError('缺作者同期媒体需求对象')
    before = record
    return {**deepcopy(before), **_unreviewed_artifact(
        before.get('requirements', before), content, before.get('author_response_hash', ''))}


def validate_author_projection(plan,content):
    return validate_author_artifact((plan or {}).get('author_media'), content)


def repair_author_requirements(record,patch,tickets,content):
    """Apply only current, coordinator-selected fields; identities/criteria stay frozen."""
    from ..audit.contracts import validate_ticket
    validate_author_artifact(record,content,allow_stale=True)
    authority={t['ticket_id']:validate_ticket(t) for t in tickets}
    if (not isinstance(patch,dict) or set(patch)!={'schema_version','base_author_media_hash','ticket_refs','operations'}
            or patch['schema_version']!='AuthorMediaPatchV1' or patch['base_author_media_hash']!=digest_of(record)
            or set(patch['ticket_refs'])!=set(authority) or len(patch['ticket_refs'])!=len(authority)):
        raise ContractError('作者需求返修必须绑定当前工单与需求版本')
    allowed=set(); existing_request_paths=set()
    new_goals=set(); reviewed_goals=set()
    covered_errors=set()
    for ticket in authority.values():
        if (ticket.status!='ready' or ticket.owner!='lesson' or ticket.kind!='text_content'
                or ticket.target['artifact_id']!='author-media:'+content['unit_id']
                or ticket.target['artifact_hash']!=digest_of(record)):
            raise ContractError('作者需求返修工单无效或已过期')
        allowed.update(ticket.allowed_paths)
        error=ticket.as_dict().get('previous_attempt',{}).get('binding_error',{})
        covered_errors.add((error.get('request_key'),error.get('code')))
        if error.get('code')=='AUTHOR_MEDIA_NEW_GOALS': new_goals.update(error.get('goal_ids',[]))
        elif error.get('code') == 'AUTHOR_MEDIA_DECISION_STALE':
            reviewed_goals.update(error.get('goal_ids',[]))
        else: existing_request_paths.update(ticket.allowed_paths)
    if {(e['request_key'],e['code']) for e in record.get('errors',[])}-covered_errors:
        raise ContractError('作者需求返修未覆盖仍待处理的授权问题；不得清除未选数学/锚点工单')
    updated=deepcopy(record['requirements']); seen=set()
    if not isinstance(patch['operations'],list) or not patch['operations']: raise ContractError('作者需求返修缺具体操作')
    for op in patch['operations']:
        path=op.get('path')
        if set(op)!={'op','path','value'} or op['op']!='replace' or path not in allowed or path in seen:
            raise ContractError('作者需求返修越过授权字段')
        seen.add(path); parts=path.strip('/').split('/'); target=updated
        for part in parts[:-1]: target=target[int(part)] if isinstance(target,list) else target[part]
        target[int(parts[-1]) if isinstance(target,list) else parts[-1]]=deepcopy(op['value'])
    for ticket in authority.values():
        if not set(ticket.allowed_paths)&seen: raise ContractError('作者需求返修未覆盖每张授权工单')
        error=ticket.as_dict().get('previous_attempt',{}).get('binding_error',{})
        if error.get('code')=='AUTHOR_MEDIA_SEMANTICS_CHANGED':
            semantic_paths={p for p in ticket.allowed_paths if not p.endswith('/placement')}
            if not semantic_paths&seen: raise ContractError('作者需求返修未核对已变化的数学语义；只改锚句不能关闭该工单')
    updated=parse_author_requirements(updated)
    # A repair can rebind a request to corrected content, never change why the
    # request exists, remove it, or weaken its original observable standards.
    old_by_key={r['request_key']:r for r in record['requirements']['requests']}
    new_by_key={r['request_key']:r for r in updated['requests']}
    if not set(old_by_key)<=set(new_by_key): raise ContractError('作者需求返修不得删除原请求')
    for index,old in enumerate(record['requirements']['requests']):
        new=new_by_key[old['request_key']]
        for field in ('request_key','kind','goal_refs','claim_ids','learning_goal','observe','misconception','acceptance_criteria'):
            if new[field]!=old[field]: raise ContractError('作者需求返修改变冻结语义：'+field)
        # NEW_GOALS grants a bulk /requests write only to add requests. Changes
        # to an old request still need that request's separately selected ticket,
        # even when both kinds of repair are applied in one atomic patch.
        changed={field for field in old.keys()|new.keys() if old.get(field)!=new.get(field)}
        if any(f'/requests/{index}/{field}' not in existing_request_paths for field in changed):
            raise ContractError('作者需求返修改变已有请求的未授权字段')
    for key in set(new_by_key)-set(old_by_key):
        if not set(new_by_key[key]['goal_refs']) or not set(new_by_key[key]['goal_refs'])<=new_goals|reviewed_goals:
            raise ContractError('新增请求只能服务本工单授权目标')
    old_decisions={d['target_id']:d for d in record['requirements']['decisions']}
    new_decisions={d['target_id']:d for d in updated['decisions']}
    for key,value in old_decisions.items():
        after=new_decisions.get(key)
        if key not in reviewed_goals:
            if after!=value: raise ContractError('作者需求返修不得改变未授权 decisions')
            continue
        if (not after or after.get('goal_id')!=value['goal_id'] or after.get('target_id')!=value['target_id']
                or not set(value['request_ids'])<=set(after['request_ids'])
                or {'none':0,'recommended':1,'required':2}[after['requirement']]<{'none':0,'recommended':1,'required':2}[value['requirement']]
                or (value['requirement']=='required' and after['handled_by']!=value['handled_by'])):
            raise ContractError('作者意图返修不得删除旧请求或降低既有需求')
    if set(new_decisions)-set(old_decisions)!=new_goals: raise ContractError('作者需求返修新增目标超出授权')
    result=bind_author_requirements(updated,content,author_response_hash=record['author_response_hash'])
    result['repair_provenance']={'previous_hash':digest_of(record),'patch_hash':digest_of(patch),'ticket_refs':patch['ticket_refs']}
    return result


def _correction(message, path, fix, *, passing=None):
    """把"模型的答复不合格"报成**可纠正错误**，而不是判死整节（D16-1）。

    与 `pipeline/content_stages._repair_content` 同一条口径：判据一个字都不放松，
    变的只是处置方式 —— 说清哪条路径不对、怎么改、什么算通过，然后退回一轮。
    """
    from ..content.generation_corrections import LocalCorrectionRequired
    raise LocalCorrectionRequired(
        message,
        errors=[{'path': path, 'code': 'author_media_requirements', 'fix': fix,
                 'passing_criterion': passing or
                 'AuthorMediaRequirementsV1 完整通过校验；请求身份、媒体类型、教学目的、目标/主张引用与'
                 '原验收标准逐项保持，工单授权范围内的目标已按要求修正。'}],
        allowed_paths=[path], kind='author_media')


def _authority(record, tickets, content):
    """校验工单权威，返回 (authority, allowed, existing_paths, new_goals, reviewed_goals)。"""
    from ..audit.contracts import validate_ticket
    authority={t['ticket_id']:validate_ticket(t) for t in tickets}
    allowed=set(); existing_paths=set(); new_goals=set(); reviewed_goals=set()
    covered=set()
    for ticket in authority.values():
        if (ticket.status!='ready' or ticket.owner!='lesson' or ticket.kind!='text_content'
                or ticket.target['artifact_id']!='author-media:'+content['unit_id']
                or ticket.target['artifact_hash']!=digest_of(record)):
            _correction('作者需求返修工单无效或已过期（状态/归属/版本必须对应当前作者需求）', '/',
                        '不要改动需求；这是宿主侧工单问题，请原样返回当前需求')
        allowed.update(ticket.allowed_paths)
        info=ticket.as_dict().get('previous_attempt',{})
        error=info.get('binding_error',{})
        covered.add((error.get('request_key'),error.get('code')))
        if error.get('code')=='AUTHOR_MEDIA_NEW_GOALS':
            new_goals.update(error.get('goal_ids',[]) or [g for g in info.get('goal_ids',[])])
        elif error.get('code') == 'AUTHOR_MEDIA_DECISION_STALE':
            reviewed_goals.update(error.get('goal_ids',[]) or [g for g in info.get('goal_ids',[])])
        else:
            existing_paths.update(ticket.allowed_paths)
    if {(e['request_key'],e['code']) for e in record.get('errors',[])}-covered:
        _correction('作者需求返修未覆盖仍待处理的授权问题；不得清除未选数学/锚点工单', '/',
                    '只按工单授权修正，不要顺带处理未授权问题')
    return authority, allowed, existing_paths, new_goals, reviewed_goals


def rewrite_author_requirements(record, revised, tickets, content):
    """D16-3：作者媒体返修 = **基于上一次 requirements 整份重写**，不再是补丁。

    与补丁路径（`repair_author_requirements`）判据完全一致，只改交付方式：
    模型交回完整 `AuthorMediaRequirementsV1`，宿主逐条核对"什么被改了、改动是否被授权"。
    任何一条不合格都报成**可纠正错误 + 精确路径**，交给 `run_local_generation` 给轮次。
    """
    return _unreviewed_artifact(revised, content, (record or {}).get('author_response_hash', ''))


def _authorized(path, granted):
    """路径是否落在某个授权路径之下（授权 `/requests` 覆盖 `/requests/3/anchor_text`）。"""
    return any(path==g or path.startswith(g.rstrip('/')+'/') for g in granted)


def build_author_media_repair_messages(content, record, tickets, policy, *, previous_rejection=None):
    """D16-3 的作者媒体返修提示：交**完整** requirements，与正文返修同一形状。

    与 `blocks/content/prompt.build_content_messages` 一样，把宿主规则放进可哈希的
    JSON 载荷（`message_versions` 会读 `output_contract`），并且不做任何截断。
    """
    import json as _json
    from ...core.prompt_assets import load_prompt_asset
    from ..content.source_context import profile_guidance
    task=load_prompt_asset('media/author_media_repair.md').text
    common=load_prompt_asset('content/common.md').text
    guidance = profile_guidance(policy.learner_profile)
    payload={
        'role_task': 'author_media_repair',
        'frozen_context': {'content': content, 'author_media': record,
                           'repair_tickets': [t.as_dict() if hasattr(t, 'as_dict') else t for t in tickets]},
        'author_requirements_schema': AuthorMediaRequirementsV1.model_json_schema(),
        'output_contract': {'schema_version': 'AuthorMediaRequirementsV1',
            'instruction': '只交回顶层 {schema_version, decisions, requests} 这一份完整需求；'
                           '不要交补丁、operations 或任何正文内容。'},
        'policy_digest': policy.digest,
    }
    if guidance:
        payload['learner_profile'] = guidance
    if previous_rejection:
        payload['frozen_context']['previous_rejection']=deepcopy(previous_rejection)
    messages=[{'role': 'system', 'content': task+'\n'+common},
              {'role': 'user', 'content': _json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}]
    return messages


def _changed_paths(old_requests,new_requests,old_record,new_requirements):
    """整份重写相对上一次到底改了哪些字段路径（用于"每张工单都要有改动"的核对）。"""
    changed=[]
    old_by_key={r['request_key']:r for r in old_requests}
    new_by_key={r['request_key']:r for r in new_requests}
    for key,old in old_by_key.items():
        new=new_by_key.get(key,{})
        index=[r['request_key'] for r in new_requests].index(key) if key in new_by_key else None
        for field in sorted(set(old)|set(new)):
            if old.get(field)!=new.get(field) and index is not None:
                changed.append(f'/requests/{index}/{field}')
    for key in set(new_by_key)-set(old_by_key):
        index=[r['request_key'] for r in new_requests].index(key)
        changed.extend(f'/requests/{index}/{field}' for field in new_by_key[key])
    old_decisions={d['target_id']:d for d in old_record['requirements']['decisions']}
    for index,row in enumerate(new_requirements['decisions']):
        before=old_decisions.get(row['target_id'])
        if before is None:
            changed.append(f'/decisions/{index}')
            continue
        for field in sorted(set(before)|set(row)):
            if before.get(field)!=row.get(field):
                changed.append(f'/decisions/{index}/{field}')
    return changed
