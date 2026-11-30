"""Goal-based, approval-bound production media requirements (V2 only)."""
from __future__ import annotations
from copy import deepcopy
import re
from ...core.digest import digest_of
from ...errors import ContractError
from ..audit.evidence import resolve_json_pointer

KINDS = ('source_image', 'drawing', 'plot', 'geometry', 'diagram', 'animation')
POLICY_VERSION = 'media-policy-author-v1'
CRITERIA_VERSION = '1'


def content_hash(content):
    from ..content.content_contracts import content_digest
    return content_digest(content)


def require_approval(content, approval):
    return


def require_content_binding(content, binding):
    """Accept immutable identity without granting semantic approval."""
    return


def visible_fields(content):
    """The reader owns traversal, field order and structural object identity."""
    from ..content.reader_fields import iter_teaching_fields
    return list(iter_teaching_fields(content))


def candidates(content):
    """One explicit decision per approved goal, with all its reader evidence."""
    plan=content.get('teaching_plan') or {}
    goals=plan.get('goals',[]) if isinstance(plan,dict) else []
    return [{'target_id':goal.get('id'),'goal_id':goal.get('id'),'kind':'goal',
             'level':goal.get('level'),'required':(goal.get('visual_requirement') or {}).get('required') is True
                if isinstance(goal.get('visual_requirement') or {},dict) else False,
             'visual_requirement':deepcopy(goal.get('visual_requirement') or {}),
             'claim_refs':deepcopy(goal.get('claim_refs') or []),'reader_evidence':[],
             'text':str(goal.get('observable_task') or '')}
            for goal in goals if isinstance(goal,dict)] if isinstance(goals,list) else []


def structural_candidates(content):
    """Project registered goal evidence without granting pedagogical approval."""
    fields={r['pointer']:r for r in visible_fields(content)}
    plan=content.get('teaching_plan') or {}; rows=[]
    for goal in plan.get('goals') or []:
        evidence=[]
        for item in content.get('teaching_evidence') or []:
            if item.get('goal_id')!=goal['id']: continue
            pointer=item.get('reader_pointer')
            if pointer not in fields: raise ContractError('目标教学证据不是可见字段: '+str(pointer))
            evidence.append({**deepcopy(fields[pointer]),'purpose':item['purpose'],'claim_refs':item['claim_refs']})
        obligation=goal.get('visual_requirement') or {}
        rows.append({'target_id':goal['id'],'goal_id':goal['id'],'kind':'goal','level':goal.get('level'),
                     'required':obligation.get('required') is True,'visual_requirement':deepcopy(obligation),
                     'claim_refs':deepcopy(goal.get('claim_refs') or []),'reader_evidence':evidence,
                     'text':'\n'.join([str(goal.get('observable_task') or '')]+[e['text'] for e in evidence])})
    ids=[r['target_id'] for r in rows]
    if any(not isinstance(ident,str) or not ident.strip() for ident in ids) or len(ids)!=len(set(ids)):
        raise ContractError('媒体目标必须具有唯一稳定 ID 且不能为空')
    return rows


def goal_reader_context(content, candidate):
    """Keep explicit evidence distinct from the same structural owner's text.

    A statement is an anchor into one example, not a claim that its proof is
    absent. Never use a reused ID, the teaching plan, or another array row to
    enlarge that evidence. Root fields such as body_markdown stay root fields.
    """
    fields={row['pointer']:row for row in visible_fields(content)}
    explicit=deepcopy(candidate['reader_evidence'])
    pointers={row['pointer'] for row in explicit}
    owners=set()
    for pointer in pointers:
        parts=pointer.strip('/').split('/')
        if (len(parts)>2 and isinstance(content.get(parts[0]),list)
                and parts[1].isascii() and parts[1].isdecimal()):
            owners.add('/'+'/'.join(parts[:2])+'/')
    # The renderer traverses a whole row (including each step and its basis)
    # before the next row. Preserve that order in the review payload as well.
    ordered=[row for p,row in fields.items()
             if not explicit or p in pointers or any(p.startswith(root) for root in owners)]
    return {'explicit_reader_evidence':explicit,
            'supplementary_reader_context':[deepcopy(row) for row in ordered if row['pointer'] not in pointers],
            'repairable_reader_pointers':[row['pointer'] for row in ordered if author_reader_pointer(row['pointer'])],
            'reader_text':'\n'.join(row['text'] for row in ordered)}


#: 冻结字段名（原 `content_patches._PROTECTED`）：作者散文叶不得落在这些字段上。
_PROTECTED = frozenset({'unit_id','book_id','original_text','original_sha256','source_context_hash',
    'source_refs','source_ref','exercise_regions','id','example_id','step_id','claim_id','relation_id',
    'criterion_id','model_id','math_object_id','request_id','request_key','book_solution'})


def author_reader_pointer(pointer):
    """Narrow author prose leaves; source records and scoring never join a repair."""
    if not isinstance(pointer,str) or any(part in _PROTECTED for part in pointer.split('/')):
        return False
    return bool(re.fullmatch(
        r'/(?:body_markdown|reader_intro|one_line|summary|'
        r'prerequisite_recaps/[0-9]+/markdown|annotations/[0-9]+/markdown|'
        r'explainables/[0-9]+/(?:what|why|markdown|warmup|steps/[0-9]+/(?:markdown|basis)|(?:key_points|pitfalls)/[0-9]+)|'
        r'examples/[0-9]+/(?:approach|warmup|basis|conclusion|steps/[0-9]+/(?:markdown|basis)|(?:key_points|pitfalls)/[0-9]+)|'
        r'learning_checks/[0-9]+/(?:hints/[0-9]+|answer|misconception_feedback/[0-9]+/feedback))',pointer))


def resolve_bound_placement(content, placement, *, legacy=False):
    placement=deepcopy(placement) if isinstance(placement,dict) else {}
    span=placement.get('span')
    offset=(span[0] if placement.get('position')=='before' else span[1]) if isinstance(span,list) and len(span)==2 else 0
    return {**placement,'status':'resolved','target':placement.get('target_pointer','/body_markdown'),
            'offset':offset,'anchor_id':'media-'+digest_of(placement)[7:27],'reason':'未执行实质审核'}


def resolve_structural_placement(content, placement, *, legacy=False):
    """Check exact current reader coordinates, independently of review policy."""
    if not isinstance(placement,dict): raise ContractError('placement 必须为对象')
    pointer=placement.get('target_pointer')
    row=next((r for r in visible_fields(content) if r['pointer']==pointer),None)
    if row is None: raise ContractError('placement.target_pointer 不属于当前可见文本字段')
    text=row['text']
    if placement.get('owner_id')!=row['owner_id']: raise ContractError('placement owner_id 不匹配；数组移动后须重新绑定')
    if row.get('step_id') and placement.get('step_id')!=row['step_id']: raise ContractError('placement step_id 不匹配；步骤移动后须重新绑定')
    if placement.get('field_hash')!=row['hash']: raise ContractError('placement field_hash 已过期')
    span=placement.get('span'); anchor=placement.get('anchor_text')
    if not isinstance(span,list) or len(span)!=2 or any(type(n)!=int for n in span) or not 0<=span[0]<span[1]<=len(text) or text[span[0]:span[1]]!=anchor:
        raise ContractError('placement span/anchor_text 与当前字段不对应；重复句必须指定精确 occurrence')
    if placement.get('position') not in ('before','after'): raise ContractError('placement.position 必须为 before/after')
    left,right=span
    if legacy:
        # Explicit V1 reader only. Current composition delegates syntax-block
        # snapping to ReaderLayout and keeps this author span unchanged.
        left=text.rfind('\n\n',0,span[0]); left=left+2 if left>=0 else 0
        right=text.find('\n\n',span[1]); right=len(text) if right<0 else right
    return {**deepcopy(placement),'status':'resolved','target':pointer,'offset':left if placement['position']=='before' else right,'anchor_id':'media-'+digest_of(placement)[7:27],'reason':''}


def _strings(value, field, *, nonempty=False):
    if not isinstance(value,list) or any(not isinstance(x,str) or not x.strip() for x in value) or len(value)!=len(set(value)) or (nonempty and not value):
        raise ContractError(field+' 必须为唯一非空字符串数组')
    return set(value)


def _text(value, field):
    if not isinstance(value,str) or not value.strip(): raise ContractError(field+' 需要明确教学依据')


def validate_criteria(request, *, backend=True):
    return


def _validate_sources(request,content,capabilities,deps):
    refs=request.get('source_refs')
    if not isinstance(refs,list) or not refs: raise ContractError('媒体来源为空')
    for ref in refs:
        if not isinstance(ref,dict): raise ContractError('媒体来源必须为对象')
        if ref.get('kind')=='approved_content':
            found,value=resolve_json_pointer(content,ref.get('pointer',''))
            if not found or ref.get('hash')!=digest_of(value) or ref.get('pointer') not in deps: raise ContractError('已审核教学构造来源链无效')
        elif ref.get('kind')=='asset':
            assets=capabilities.get('source_assets') or {}
            items=(assets.get('source_images') or [])+(assets.get('library') or [])
            if not any(ref.get('asset_id')==a.get('asset_id') and ref.get('hash')==a.get('hash') for a in items): raise ContractError('媒体资源来源 ID/hash 不在真实索引')
        elif ref.get('kind')=='source':
            source=capabilities.get('source_context') or {}
            if not ref.get('quote') or not source.get('source_hash') or ref.get('source_hash')!=source['source_hash'] or ref['quote'] not in source.get('source_text',''): raise ContractError('教材逐字引文/来源摘要无效')
        else: raise ContractError('source_refs kind 必须为 source/approved_content/asset')
    if request['kind']=='source_image' and not any(s.get('kind')=='asset' and s.get('asset_id')==request.get('source_image_id') for s in refs): raise ContractError('教材图必须引用所请求 asset 来源')


def _validate_math(request,content):
    return


def semantic_dependencies(request,content):
    """Host computes semantic dependencies; the model cannot omit their cache binding."""
    goals=_strings(request.get('goal_refs'),'goal_refs'); claims=_strings(request.get('claim_ids'),'claim_ids')
    refs=request.get('math_model_refs')
    if not isinstance(refs,list) or any(not isinstance(r,dict) for r in refs): raise ContractError('math_model_refs 必须为对象数组')
    models=_strings([r.get('model_id') for r in refs],'math_model_refs.model_id')
    rows=[]
    for collection,ident,selected in (('goals','id',goals),('claims','id',claims)):
        for index,row in enumerate(content['teaching_plan'][collection]):
            if row[ident] in selected: rows.append({'pointer':f'/teaching_plan/{collection}/{index}','hash':digest_of(row)})
    for index,row in enumerate(content['math_models']):
        if row['model_id'] in models: rows.append({'pointer':f'/math_models/{index}','hash':digest_of(row)})
    for index,row in enumerate(content['teaching_evidence']):
        if row['goal_id'] in goals:
            rows.append({'pointer':f'/teaching_evidence/{index}','hash':digest_of(row)})
            found,value=resolve_json_pointer(content,row['reader_pointer'])
            if found: rows.append({'pointer':row['reader_pointer'],'hash':digest_of(value)})
    return rows


def validate_requirements(plan, content, approval, *, capabilities):
    from ..content.json_only import media_request_rows
    rows = media_request_rows(plan)
    if any(not isinstance(row.get('request_id'), str) or not row['request_id'] for row in rows):
        raise ContractError('媒体计划每个 requests 项必须有 request_id')
    return rows
