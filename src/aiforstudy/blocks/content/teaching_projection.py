"""Compile presentation roles without changing the approved reader document."""
import hashlib
import json
import re
from collections.abc import Mapping
from .content_contracts import as_dict, content_digest
from ..render.layout import _blocks
from ...errors import ContractError


_QUOTE_HINT = ('quote 须在 reader_pointer 指向的字段中唯一匹配（落在单个 Markdown 块内时自动吸附该完整块；跨多个块时须覆盖完整 Markdown 块）。'
               '也可以省略 quote 来选中整个字段。')
_EVIDENCE = '/teaching_evidence'
_ROLES = ('main', 'proof', 'worked_example')


class TeachingPresentationError(ContractError):
    """Author-correctable declaration errors, each with its original JSON pointer."""

    def __init__(self, findings):
        self.findings = findings
        super().__init__('；'.join(f"{row['json_pointer']}: {row['problem']}" for row in findings))


def _finding(path, problem, repair_hint):
    return {'json_pointer': path, 'problem': problem, 'repair_hint': repair_hint}


def _find_quote_span(raw, quote):
    start = raw.find(quote)
    if start >= 0:
        if raw.find(quote, start + 1) >= 0:
            raise ValueError('teaching evidence quote ambiguous (multiple matches)')
        return start, start + len(quote)
    parts = quote.strip().split()
    if parts:
        pattern = r'\s+'.join(re.escape(part) for part in parts)
        matches = list(re.finditer(pattern, raw))
        if len(matches) == 1:
            return matches[0].start(), matches[0].end()
        if len(matches) > 1:
            raise ValueError('teaching evidence quote ambiguous (multiple matches)')
    raise ValueError('teaching evidence quote missing')


def _selected_blocks(raw, blocks, quote):
    if not isinstance(quote, str):
        raise ValueError('teaching evidence quote must be a string')
    if quote:
        start, end = _find_quote_span(raw, quote)
    else:
        start, end = 0, len(raw)
    candidates = [b for b in blocks if b['source_start_cp'] < end and b['source_end_cp'] > start]
    if not candidates:
        raise ValueError('teaching evidence must select complete Markdown blocks')
    if len(candidates) == 1 and quote:
        block = candidates[0]
        if not raw[start:block['source_start_cp']].strip() and not raw[block['source_end_cp']:end].strip():
            return [block['block_id']]
    if any(raw[b['source_start_cp']:min(start, b['source_end_cp'])].strip()
           or raw[max(end, b['source_start_cp']):b['source_end_cp']].strip()
           for b in candidates):
        raise ValueError('teaching evidence must select complete Markdown blocks')
    return [b['block_id'] for b in candidates]


def _claim_problem(row, claims):
    refs = row.get('claim_refs')
    if not isinstance(refs, list) or any(not isinstance(ref, str) for ref in refs):
        return 'claim_refs must be an array of teaching claim IDs'
    unknown = [ref for ref in refs if ref not in claims]
    if unknown:
        return 'unknown teaching claim: ' + ', '.join(unknown)


def compile_reader_roles(reader, declarations, *, claims=None):
    """Resolve declarations against a single tokenization of the reader's Markdown."""
    # Hand-authored callers can supply an iterable of declaration records.
    declarations = [row.as_dict() if hasattr(row, 'as_dict') else row for row in declarations]
    r = as_dict(reader)
    fields = {b['json_pointer']: b for b in r['blocks']}
    syntax = _blocks(r) if declarations else []
    by_pointer = {}
    for block in syntax:
        by_pointer.setdefault(block['target_pointer'], []).append(block)

    findings, selected, owners = [], [], {}
    for index, row in enumerate(declarations):
        path = f'{_EVIDENCE}/{index}'
        if not isinstance(row, Mapping):
            findings.append(_finding(path, 'teaching evidence must be an object',
                '将该项写成对象，reader_pointer 指向已存在的非空读者文本字段。' + _QUOTE_HINT))
            continue
        if claims is not None and (problem := _claim_problem(row, claims)):
            findings.append(_finding(path, problem,
                '将 claim_refs 写为已有 teaching_plan.claims 的 id 数组，没有关联主张时可用空数组。'))
        role = row.get('reader_role')
        if role is not None and role not in _ROLES:
            findings.append(_finding(path, f'invalid reader role: {role!r}',
                '将 reader_role 设为 main、proof 或 worked_example，也可以省略此字段。'))
        pointer = row.get('reader_pointer')
        field = fields.get(pointer) if isinstance(pointer, str) else None
        if not field or field.get('raw_source'):
            findings.append(_finding(path, f'invalid teaching evidence pointer: {pointer!r}',
                'reader_pointer 必须指向已有的非空读者文本叶字段，例如 /body_markdown。不能指向容器或原书习题。' + _QUOTE_HINT))
            continue
        try:
            block_ids = _selected_blocks(field['raw_text'], by_pointer.get(pointer, ()), row.get('quote', ''))
        except ValueError as exc:
            findings.append(_finding(path, f'{pointer}: {exc}', _QUOTE_HINT))
            continue
        selected.append(block_ids)
        if role in _ROLES:
            for key in block_ids:
                owners.setdefault(key, []).append((index, role))

    assignments, reported = {}, set()
    for key, rows in owners.items():
        first, role = rows[0]
        assignments[key] = role
        if any(other != role for _, other in rows) and tuple(rows) not in reported:
            reported.add(tuple(rows))
            pointer = declarations[first]['reader_pointer']
            details = '、'.join(f'{_EVIDENCE}/{index} ({name})' for index, name in rows)
            findings.append(_finding(_EVIDENCE, f'conflicting teaching roles for Markdown block {key} in {pointer}: {details}',
                '同一 Markdown 块只能有一种显式 reader_role。统一这些声明的角色，或用 quote 选择互不重叠的完整块。' + _QUOTE_HINT))
    if findings:
        raise TeachingPresentationError(findings)
    regions = [{'block_id': b['block_id'], 'reader_block_id': b['field_id'],
                'reader_pointer': b['target_pointer'], 'source_start_cp': b['source_start_cp'],
                'source_end_cp': b['source_end_cp'], 'reader_role': assignments[b['block_id']]}
               for b in syntax if b['block_id'] in assignments]
    return {'roles': assignments, 'regions': regions}, selected


def compile_teaching_presentation(content, reader):
    c, r = as_dict(content), as_dict(reader)
    if r.get('content_hash') != content_digest(c) or r.get('unit_id') != c.get('unit_id'):
        raise ContractError('reader document does not match content')
    plan = c.get('teaching_plan')
    rows = plan.get('claims') if isinstance(plan, dict) else None
    findings = []
    if isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get('id'), str) for row in rows):
        claims = {row['id'] for row in rows}
    else:
        claims = None
        findings.append(_finding('/teaching_plan/claims', 'invalid teaching claim list',
            '将 teaching_plan.claims 写为含有字符串 id 的主张对象数组，供教学展示声明的 claim_refs 引用。'))
    evidence = c.get('teaching_evidence')
    if not isinstance(evidence, list):
        findings.append(_finding(_EVIDENCE, 'teaching_evidence must be an array',
            '将 teaching_evidence 写成数组，每条声明为一个对象。'))
        raise TeachingPresentationError(findings)
    try:
        projection, selections = compile_reader_roles(r, evidence, claims=claims)
    except TeachingPresentationError as exc:
        findings.extend(exc.findings)
    if findings:
        raise TeachingPresentationError(findings)
    coverage = {key: [] for key in claims}
    for row, selected in zip(evidence, selections):
        field = next(b for b in r['blocks'] if b['json_pointer'] == row['reader_pointer'])
        visible = not field.get('collapsed') or field.get('disclosure_part') == 'core'
        if (row.get('reader_role') or 'main') == 'main' and visible:
            for claim in row['claim_refs']:
                for block_id in selected:
                    if projection['roles'].get(block_id, 'main') != 'main': continue
                    if block_id not in coverage[claim]: coverage[claim].append(block_id)
    return bind_teaching_presentation(r, projection, coverage)


def bind_teaching_presentation(reader, projection, coverage=None):
    """Bind a compiled projection to this exact final reader document."""
    r = as_dict(reader)
    binding = [r['unit_id'], r['content_hash']] + [[str(b.get(k, '')) for k in ('block_id','json_pointer','raw_text','markdown','visible_text','anchor','group','owner_id','field_label')] + [[str(x) for x in b.get('source_map', [])], [[str(span.get(k, '')) for k in ('visible_start','visible_end','raw_start','raw_end')] for span in b.get('marker_spans', [])]] for b in r['blocks']]
    binding_hash = 'sha256:' + hashlib.sha256(json.dumps(binding, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return {'schema_version': 'TeachingPresentationV1', 'content_hash': r['content_hash'], 'binding_hash': binding_hash,
            'reader_document_hash': content_digest(r), **projection, 'claim_main_blocks': coverage or {}}
