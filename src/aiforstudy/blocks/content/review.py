"""Criterion-based review: a model may supply verdicts, never coverage authority.

The host freezes applicability and evidence identities before dispatch. Quotation
validation proves what was inspected; semantic correctness remains the named
reviewer's responsibility and is reported separately from mathematical checks.
"""
from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
import json

from .content_contracts import JsonRecord, as_dict, content_digest
from ...errors import ContractError


STATUSES = frozenset({"pass", "fail", "unknown", "not_applicable", "not_run"})


class ReviewReport(JsonRecord):
    """Immutable-by-copy host report retaining the actual individual verdicts."""


class ReviewProtocolError(ContractError):
    """Exact batch diagnostics survive the existing bounded reviewer ticket path."""
    def __init__(self, errors):
        self.errors = deepcopy(errors)
        super().__init__(json.dumps({'schema_version':'ContentReviewProtocolErrorsV1',
            'repair_scope':'review_response_only','errors':self.errors}, ensure_ascii=False))


def _row(value):
    return as_dict(value) if hasattr(value, "as_dict") else deepcopy(dict(value))


def build_evidence_catalog(content, reader_document, source_context, math_report=None):
    """Project exact current quotes and independent source obligations by ID.

    An author's absent claim cannot remove a source requirement. References to a
    claim which the author failed to define cannot manufacture reader coverage.
    """
    c, doc, context = _row(content), _row(reader_document), _row(source_context)
    h, unit = content_digest(c), "unit:" + c["unit_id"]
    claims = {r["id"]: r for r in c.get("teaching_plan", {}).get("claims", [])}
    goal_ids = {r['id'] for r in c.get('teaching_plan', {}).get('goals', [])}
    direct_sources = {cid: {ref["obligation_id"] for ref in row.get("source_refs", [])
                            if ref.get("obligation_id")}
                      for cid, row in claims.items()}
    claim_sources, claim_quotes = {}, {}

    def resolve(cid, visiting):
        if cid in visiting or cid not in claims:
            raise ContractError("unresolved/cyclic claim source dependency: " + cid)
        if cid in claim_sources:
            return claim_sources[cid], claim_quotes[cid]
        source_ids, quotes = set(direct_sources[cid]), set()
        for ref in claims[cid].get("source_refs", []):
            if ref.get("claim_id"):
                inherited, inherited_quotes = resolve(ref["claim_id"], visiting | {cid})
                source_ids.update(inherited)
                quotes.update(inherited_quotes)
            if ref.get("kind") in {"textbook", "source"} and ref.get("quote"):
                if ref["quote"] not in context["source_text"]:
                    # 用户决定（2026-10-11）：**引文逐字校验已删除**，不再是阻塞判据。
                    # 这里只做"这条引文能否当证据"的入目录筛选：不能在冻结原文里定位的引文
                    # 直接不进证据目录（后续判词会报缺证据，属可反馈的问题）。
                    # 原来抛 ContractError 会让**整个 text_audit 阶段**失败 →
                    # 媒体/审计/交互/渲染全部连锁阻塞，读者什么都拿不到
                    # （实测 run-20261012-083036）。
                    continue
                quotes.add(ref["quote"])
        claim_sources[cid], claim_quotes[cid] = source_ids, quotes
        return source_ids, quotes

    for cid in claims:
        resolve(cid, set())
    # An explicit visible anchor permits inspection of its whole structural
    # reader object. This is inspection scope only: `represented` below still
    # changes solely for the exact teaching_evidence pointer.
    from .reader_fields import _leaves, _registry_tree
    visible = {pointer for pointer, *_ in _leaves(c, _registry_tree())
               if not pointer.startswith('/exercise_regions/')}

    def owner(pointer):
        if pointer not in visible:
            return None
        parts = pointer.split('/')
        if len(parts) > 3 and isinstance(c.get(parts[1]), list):
            return '/' + '/'.join(parts[1:3]) + '/'
        return None

    owner_subjects = {}
    for entry in c.get('teaching_evidence', []):
        root = owner(entry.get('reader_pointer'))
        if root is None:
            continue
        subjects = owner_subjects.setdefault(root, set())
        subjects.update(set(entry.get('claim_refs', [])) & set(claims))
        if entry.get('goal_id') in goal_ids:
            subjects.add(entry['goal_id'])
        for cid in set(entry.get('claim_refs', [])) & set(claims):
            subjects.update(claim_sources[cid])
    catalog = {
        "source:" + unit: {"kind": "source", "content_hash": h,
                            "text": context["source_text"], "subject_ids": [unit]}
    }
    represented = set()
    for block in doc["blocks"]:
        pointer = block["json_pointer"]
        subjects = {unit}
        root = owner(pointer)
        if root is not None:
            subjects.update(owner_subjects.get(root, ()))
        if pointer.startswith('/exercise_regions/'):
            parts=pointer.split('/')
            try:
                subjects.add(c['exercise_regions'][int(parts[2])]['id'])
            except (KeyError, IndexError, ValueError) as exc:
                raise ContractError('exercise reader evidence has no current source region') from exc
        if pointer.startswith('/learning_checks/'):
            parts = pointer.split('/')
            try:
                index = int(parts[2])
                if index < 0 or str(index) != parts[2]: raise ValueError('noncanonical owner index')
                check = c['learning_checks'][index]
            except (KeyError, IndexError, ValueError) as exc:
                raise ContractError('learning-check reader evidence has no current owner') from exc
            # Current schema declares goals directly and claims via SourceRef.
            # This grants inspection scope, not teaching/source coverage.
            subjects.update(set(check.get('goal_refs', [])) & goal_ids)
            for ref in check.get('source_refs', []):
                cid = ref.get('claim_id')
                if ref.get('kind') in {'derived', 'content'} and cid in claims:
                    subjects.add(cid)
                    subjects.update(claim_sources[cid])
        for entry in c.get("teaching_evidence", []):
            if entry.get("reader_pointer") != pointer:
                continue
            # The link itself is not mathematical evidence; it only bounds what
            # the reviewer must inspect when judging this claim or learning goal.
            valid_claims = set(entry.get("claim_refs", [])) & set(claims)
            subjects.update(valid_claims)
            if entry.get("goal_id"):
                subjects.add(entry["goal_id"])
            for cid in valid_claims:
                subjects.update(claim_sources[cid])
                represented.update(direct_sources[cid])
        catalog["reader:" + block["block_id"]] = {
            "kind": "reader", "content_hash": h, "text": block["visible_text"],
            "subject_ids": sorted(subjects), "json_pointer": pointer,
            "block_id": block["block_id"],
        }
    source_text = context["source_text"]
    from .exercise_regions import bind_exercise_regions
    for region in bind_exercise_regions(c.get('exercise_regions',[]), context, stored=True):
        catalog['source:exercise:'+region['id']] = {
            'kind':'source', 'content_hash':h, 'text':region['raw_markdown'],
            'subject_ids':[unit,region['id']], 'source_id':region['id']}
    for cid, quotes in claim_quotes.items():
        goal_ids = {g["id"] for g in c.get("teaching_plan", {}).get("goals", [])
                    if cid in g.get("claim_refs", [])}
        for index, quote in enumerate(sorted(quotes)):
            catalog[f"source:claim:{cid}:{index}"] = {
                "kind": "source", "content_hash": h, "text": quote,
                "subject_ids": sorted({unit, cid} | goal_ids | claim_sources[cid]),
            }
    for obligation in context.get("source_obligations", []):
        oid, quote = obligation["id"], obligation["source_excerpt"]
        if not quote.strip() or quote not in source_text:
            raise ContractError("source obligation quote is absent from frozen source: " + oid)
        subject_claims = {cid for cid, refs in claim_sources.items() if oid in refs}
        goal_ids = {goal["id"] for goal in c.get("teaching_plan", {}).get("goals", [])
                    if set(goal.get("claim_refs", [])) & subject_claims}
        catalog["source:" + oid] = {
            "kind": "source", "content_hash": h, "text": quote,
            "subject_ids": sorted({unit, oid} | subject_claims | goal_ids),
            "source_id": oid,
        }
        if oid not in represented:
            catalog["absence:" + oid] = {
                "kind": "absence", "content_hash": h, "subject_ids": [oid],
                "source_id": oid,
                "parent_pointer": "/teaching_evidence" if subject_claims else "/teaching_plan/claims",
            }
    for row in (_row(math_report).get("checks", []) if math_report is not None else []):
        cid = row.get("claim_id")
        if cid not in claims:
            raise ContractError("mathematical check refers to an unknown content claim")
        if not row.get('relation_id'):
            raise ContractError('mathematical evidence lacks current relation identity')
        eid = "math:" + str(row.get("model_id", "")) + ":" + row['relation_id']
        if eid in catalog:
            raise ContractError("duplicate mathematical check evidence identity")
        catalog[eid] = {**deepcopy(row), "kind": "math_check", "content_hash": h,
                        "subject_ids": sorted({unit, cid} | claim_sources[cid])}
    return catalog


def validate_verdicts(items, response, evidence_catalog) -> ReviewReport:
    """Validate an exact batch of frozen criteria against current evidence.

    Missing/duplicate verdicts are protocol failures. Unknown or not-run checks
    remain explicit unresolved checks, rather than being silently omitted.
    """
    frozen = [_row(item) for item in items]
    if not frozen:
        raise ContractError("review requires host-applicable criteria")
    expected = {}
    for item in frozen:
        cid = item.get("criterion_id")
        if not isinstance(cid, str) or not cid or cid in expected:
            raise ContractError("missing/duplicate host criterion ID")
        if type(item.get("version")) is not int or item["version"] < 1:
            raise ContractError("host criterion requires positive integer version")
        if not item.get("content_hash") or not item.get("policy_digest"):
            raise ContractError("host criterion lacks current input/policy binding")
        expected[cid] = item
    hashes = {item["content_hash"] for item in frozen}
    policies = {item["policy_digest"] for item in frozen}
    if len(hashes) != 1 or len(policies) != 1:
        raise ContractError("review batch mixes content or policy versions")
    errors = []

    def issue(code, path, actual, item=None, *, ref=None, passing=None, **detail):
        error = {'code':code, 'path':path, 'actual':deepcopy(actual),
                 'criterion_id':item.get('criterion_id') if item else None,
                 'subject_id':item.get('subject_id') if item else None,
                 'passing_criterion':passing or 'Return the exact frozen criterion and valid current evidence; do not change content, applicability or verdict meaning.'}
        if ref is not None and item is not None:
            eligible = {eid:entry for eid,entry in evidence_catalog.items()
                        if entry.get('content_hash') == item['content_hash']}
            error['allowed_evidence_ids'] = list(eligible)
            quote = ref.get('quote')
            original = evidence_catalog.get(ref.get('evidence_id')) if isinstance(ref.get('evidence_id'), str) else None
            kind = original.get('kind') if original else None
            error['candidates'] = [dict(evidence_id=eid, quote=quote) for eid,entry in eligible.items()
                if entry.get('kind') in {'reader','source'} and (kind is None or entry['kind'] == kind)
                and isinstance(quote,str) and quote.strip() and quote in entry.get('text','')]
            eid = ref.get('evidence_id')
            if (code == 'invalid_evidence_quote' and not error['candidates']
                    and isinstance(eid,str) and eid in eligible
                    and kind in {'reader','source'} and eligible[eid].get('text','').strip()):
                # Offer the exact existing block, never a fuzzy rewrite. The
                # reviewer must still choose a relevant slice and judge meaning.
                error['candidates'] = [dict(evidence_id=eid, quote=eligible[eid]['text'])]
        error.update(detail)
        errors.append(error)

    if not isinstance(response, Mapping):
        issue('invalid_response', '', response)
        raise ReviewProtocolError(errors)
    if set(response) != {'verdicts'}:
        issue('invalid_response_fields', '', sorted(response))
    rows = response.get('verdicts')
    if not isinstance(rows, list):
        issue('invalid_verdicts', '/verdicts', rows)
        raise ReviewProtocolError(errors)
    if len(rows) != len(expected):
        issue('verdict_count', '/verdicts', len(rows), expected_count=len(expected))
    seen, validated = set(), []
    blocking, warnings = [], []
    allowed = {'criterion_id', 'version', 'status', 'reason', 'evidence_refs',
               'reason_code', 'repair_instructions'}
    for index, raw in enumerate(rows):
        path = f'/verdicts/{index}'
        if not isinstance(raw, dict):
            issue('invalid_verdict', path, raw)
            continue
        row = deepcopy(raw)
        cid = row.get('criterion_id')
        if not isinstance(cid,str) or cid not in expected:
            issue('unknown_criterion', path+'/criterion_id', cid,
                  allowed_criterion_ids=list(expected))
            continue
        item = expected[cid]
        if set(raw) - allowed:
            issue('untrusted_verdict_fields', path, sorted(set(raw)-allowed), item)
        if cid in seen:
            issue('duplicate_criterion', path+'/criterion_id', cid, item)
        seen.add(cid)
        if type(row.get('version')) is not int or row['version'] != item['version']:
            issue('changed_criterion_version', path+'/version', row.get('version'), item,
                  expected_version=item['version'])
        status = row.get('status')
        if not isinstance(status,str) or status not in STATUSES:
            issue('unknown_criterion_status', path+'/status', status, item)
        if not isinstance(row.get('reason'),str) or not row['reason'].strip():
            issue('missing_reason', path+'/reason', row.get('reason'), item)
        if status == 'not_applicable' and item.get('applicable',True):
            issue('changed_applicability', path+'/status', status, item)
        if item.get('applicable',True) is False and status != 'not_applicable':
            issue('changed_applicability', path+'/status', status, item)
        refs = row.get('evidence_refs')
        if not isinstance(refs,list):
            issue('invalid_evidence_refs', path+'/evidence_refs', refs, item)
            continue
        for ref_index, ref in enumerate(refs):
            ref_path = path+f'/evidence_refs/{ref_index}'
            if not isinstance(ref,dict):
                issue('invalid_evidence_reference', ref_path, ref, item)
                continue
            if set(ref) - {'evidence_id','quote'}:
                issue('untrusted_evidence_fields', ref_path, sorted(set(ref)-{'evidence_id','quote'}), item)
            eid = ref.get('evidence_id')
            if not isinstance(eid,str) or not eid:
                issue('invalid_evidence_id', ref_path+'/evidence_id', eid, item, ref=ref)
                continue
            if eid not in evidence_catalog:
                issue('unknown_evidence_id', ref_path+'/evidence_id', eid, item, ref=ref)
                continue
            entry = evidence_catalog[eid]
            kind = entry.get('kind')
            quote = ref.get('quote')
            if entry.get('content_hash') != item['content_hash']:
                issue('stale_evidence', ref_path+'/evidence_id', eid, item, ref=ref)
            # Subject links locate evidence; the reviewer judges its relevance.
            # Repeated optional references do not change the semantic verdict.
            if kind in {'reader','source'}:
                # The current evidence ID locates the frozen original. R8
                # removes verbatim matching; the review still owns fidelity.
                if 'quote' in ref and not isinstance(quote,str):
                    issue('invalid_evidence_quote', ref_path+'/quote', quote, item, ref=ref,
                          passing='Omit quote or provide a string; any excerpt or summary must retain the current evidence conditions and conclusion.')
            elif kind == 'absence':
                if not entry.get('parent_pointer') or not entry.get('source_id'):
                    issue('invalid_absence_evidence', ref_path+'/evidence_id', eid, item, ref=ref)
                # This catalog entry records an absent metadata binding, not
                # absent teaching text. The reviewer checks the full candidate.
            elif kind == 'math_check':
                if status == 'pass' and entry.get('status') == 'fail':
                    issue('math_evidence_cannot_pass', ref_path+'/evidence_id', eid, item, ref=ref)
            else:
                issue('unknown_evidence_kind', ref_path+'/evidence_id', eid, item, ref=ref)
        validated.append(row)
        if status not in ('pass','not_applicable'):
            finding = {**row, 'rule_id':item['rule_id'], 'subject_id':item['subject_id'],
                       'expected':item['expected'], 'repair_hint':item.get('repair_hint','')}
            (blocking if item.get('required',True) else warnings).append(finding)
    for cid in expected.keys()-seen:
        issue('missing_criterion', '/verdicts', None, expected[cid])
    if errors:
        raise ReviewProtocolError(errors)
    return ReviewReport(
        schema_version="ReviewReportV2", input_hash=next(iter(hashes)),
        policy_digest=next(iter(policies)), item_digest=content_digest({"items": frozen}),
        evidence_digest=content_digest(evidence_catalog),
        verdicts=validated, blocking_issues=blocking, warnings=warnings,
        decision="needs_review" if blocking else "accepted",
    )


def external_review_items(content, policy, tickets=()):
    """Additional frozen standards from persisted media discoveries.

    They add to the mandatory teaching policy; neither a model nor a media
    report can remove a base criterion or declare its own discovery resolved.
    """
    from ..audit.contracts import validate_ticket
    c = _row(content)
    result, seen = [], set()
    for raw in tickets:
        ticket = validate_ticket(_row(raw))
        if (ticket.target.get('rule') != 'POST_MEDIA_CONTENT'
                or ticket.owner != 'lesson' or ticket.kind != 'text_content'
                or ticket.unit_id != c['unit_id']
                or ticket.target['artifact_id'] != 'lesson:' + c['unit_id']):
            raise ContractError('invalid external content repair authority')
        if ticket.ticket_id in seen:
            raise ContractError('duplicate external content repair authority')
        seen.add(ticket.ticket_id)
        for criterion in ticket.criteria:
            if not criterion.required:
                continue
            result.append({'criterion_id': 'external:' + ticket.ticket_id + ':' + criterion.criterion_id,
                'version': criterion.version, 'rule_id': 'POST_MEDIA_CONTENT',
                'subject_id': 'unit:' + c['unit_id'], 'content_hash': content_digest(c),
                'policy_digest': policy.digest, 'required': True, 'applicable': True,
                'expected': criterion.expected, 'repair_hint': ticket.repair_instructions['action'],
                'required_evidence_kinds': [],
                'ticket_id': ticket.ticket_id})
    return tuple(result)


BALANCED_CRITERIA = (
    ('CONTENT-KNOWLEDGE', '核对事实、公式、符号含义、先修、模型画面、必要条件与全部原书例题。以下实质硬错必须判 fail（禁止降级 warning）：①向量行/列、转置或方向符号写反导致数学前后矛盾；②标题或导语声明的条件/条目数量与实际列出不符（如宣称五条只列四条）；③corrections 编造与原文不符的虚假勘误；④已声明为原书例题但窜改原题干。对照前文目录与本节登记的 summary。author_media 请求在 media 阶段按 placement 挂载，有对应请求的指图语不要报错或发警告。'),
    ('CONTENT-STEPS', '概念不强求证明。定理、性质、推论、模型和例题逐步核对动机、合法性依据与成立条件，缺依据、隐去条件、跳步或已声明原书例题缺少教学解答步骤必须判 fail（禁止降级 warning）。首次定理完整内嵌且不得在主线重复抄写定理或裸露长证明，所有证明默认折叠。启发、实例衔接及节奏问题仅 warning。'),
    ('CONTENT-SELF-CHECKS', '按 ASSESSMENT-ALIGNMENT 逐选项独立验算，错题、无解、多解、超纲、判分或解析矛盾判 fail。每节 1–2 道辨误微检，缺题、题量偏差或繁琐手算仅 warning。'),
)

BALANCED_REVIEW_ID = 'CONTENT-SUBSTANTIVE'


def review_content(content, reader_document, source_context, items, math_report, client,
                   *, response_sink=None, correction_journal=None, author_media=None,
                   available_theorem_names=None, issues=()):
    """Review the complete candidate once, with bounded JSON format corrections."""
    from ...contracts.review import parse_review_result, review_result
    from ...core.review_mode import review_enabled, unreviewed
    from .content_policy import beat_length_warnings, load_content_policy
    from ...pipeline.services import reraise_control_error
    from .generation_corrections import run_local_generation
    from .prompt import build_content_messages

    if not review_enabled():
        return ReviewReport(unreviewed())
    context = _row(source_context)
    request = {
        'source_context': context, 'candidate_content': _row(content),
        'criteria': [{'criterion_id': key, 'expected': expected} for key, expected in BALANCED_CRITERIA],
        'author_media': author_media, 'previous_issues': list(issues),
        'available_theorem_names': available_theorem_names or [],
    }
    messages = build_content_messages('reviewer', request, load_content_policy(context.get('learner_profile')))
    unit = context['unit_id']
    retained = {}
    try:
        result = run_local_generation(messages, client, lambda raw: parse_review_result(raw, retained=retained),
            tag=f'content-review:{unit}:0', correction_tag=f'content-review-correction:{unit}',
            response_sink=response_sink, correction_journal=correction_journal, max_corrections=2, correction_guard=False)
    except Exception as exc:
        reraise_control_error(exc)
        if not retained.get('blocking_issues'):
            raise
        result = review_result('fail', retained['blocking_issues'], warnings=retained.get('warnings', []))
    warnings = beat_length_warnings(request['candidate_content'])
    if warnings:
        result['warnings'].extend(warnings)
        if result['status'] == 'pass':
            result['status'] = 'warn'
    return ReviewReport(result)
