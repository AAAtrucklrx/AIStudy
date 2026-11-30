"""The lesson projection shared by media prompts, workers and cache identity.

A media program needs the passage it illustrates, not the whole book. The full
approval used to carry the book-wide reference catalog (~550 entries) into every
request, so media generation spent most of its budget reading and thinking about
unrelated material. Validation still uses the full content and approval; this
module decides what the maker and its isolated program can read.

Confirmed rule (2026-10-16): related excerpts plus a one-line-per-block outline
of the current section.
"""
from __future__ import annotations

from copy import deepcopy
import re
from ...core.review_mode import current_review_mode
from ..audit.evidence import resolve_json_pointer

OUTLINE_CHARS = 90
LINK = re.compile(r'\[\[([A-Z]+):([^|\]]+)(?:\|[^\]]*)?\]\]')
BLOCK_LISTS = ('examples', 'explainables', 'annotations', 'learning_checks')
GENERATION_INPUT_VERSION = 'MediaGenerationInputV2'


def generation_request(request):
    """Keep production semantics, leaving host-only binding receipts on the host.

    Pointer hashes certify the complete source field; they are not an additional
    media instruction. The selected field values are included by the slicer.
    Exact offsets and ownership identify the reader mount, not the picture.
    """
    result = deepcopy(request)
    for key in ('criteria_digest', 'review_outcome'):
        result.pop(key, None)
    placement = result.get('placement')
    if isinstance(placement, dict):
        for key in ('field_hash', 'span', 'owner_id', 'step_id', 'position', 'anchor_id', 'offset', 'status', 'reason'):
            placement.pop(key, None)
    if 'dependency_paths' in result:
        result['dependency_paths'] = [
            {'pointer': row.get('pointer')} if isinstance(row, dict) else {'pointer': row}
            for row in result['dependency_paths'] or []]
    for ref in result.get('source_refs') or []:
        if isinstance(ref, dict) and ref.get('kind') == 'approved_content' and ref.get('pointer'):
            for key in ('hash', 'source_hash'):
                ref.pop(key, None)
    return result


def _one_line(text, limit=OUTLINE_CHARS):
    text = ' '.join(str(text or '').split())
    match = re.search(r'[。；！？.!?]', text)
    if match and match.end() <= limit:
        return text[:match.end()]
    return text if len(text) <= limit else text[:limit] + '…'


def _paragraphs(markdown):
    return [part for part in re.split(r'\n\s*\n', markdown or '') if part.strip()]


def _block_summary(item):
    label = item.get('label') or item.get('title') or item.get('name') or ''
    body = next((item[key] for key in ('statement', 'what', 'markdown', 'prompt', 'question', 'conclusion')
                 if isinstance(item.get(key), str) and item[key].strip()), '')
    return {'id': item.get('id', ''), 'label': label, 'summary': _one_line(body)}


def section_outline(content):
    """Headings, one lead line per body paragraph, and one line per teaching block."""
    body = []
    for paragraph in _paragraphs(content.get('body_markdown')):
        line = paragraph.strip()
        body.append(line if line.startswith('#') else _one_line(line.lstrip('> ')))
    blocks = {name: [_block_summary(item) for item in content.get(name) or [] if isinstance(item, dict)]
              for name in BLOCK_LISTS if content.get(name)}
    return {'title': content.get('title', ''), 'body': body, 'blocks': blocks}


def _pointer_parts(pointer):
    if not isinstance(pointer, str) or not pointer.startswith('/'):
        return []
    return [part.replace('~1', '/').replace('~0', '~') for part in pointer[1:].split('/')]


def _top_item(content, pointer):
    """The whole top-level teaching item a pointer lands in (e.g. one example)."""
    parts = _pointer_parts(pointer)
    # A semantic dependency can point inside teaching_plan/goals/0, not just
    # inside a top-level block array. Select that row rather than the whole plan.
    value = content
    for index, part in enumerate(parts):
        if isinstance(value, list):
            if not part.isdigit() or int(part) >= len(value):
                return None, None
            return '/' + '/'.join(parts[:index + 1]), value[int(part)]
        if not isinstance(value, dict) or part not in value:
            return None, None
        value = value[part]
    if parts and parts[0] in content and parts[0] != 'body_markdown':
        return '/' + parts[0], content[parts[0]]
    return None, None


def _body_excerpt(content, anchor):
    paragraphs = _paragraphs(content.get('body_markdown'))
    anchor = (anchor or '').strip()
    hits = [i for i, paragraph in enumerate(paragraphs) if anchor and anchor in paragraph]
    if not hits:
        # Unknown position: the body itself is small, so keep all of it rather
        # than risk omitting the passage the media illustrates.
        return '\n\n'.join(paragraphs)
    start, end = max(0, hits[0] - 1), min(len(paragraphs), hits[-1] + 2)
    return '\n\n'.join(paragraphs[start:end])


def related_excerpts(content, request):
    excerpts = []
    seen = set()

    def add(pointer, value):
        if pointer and pointer not in seen and value not in (None, '', [], {}):
            seen.add(pointer)
            excerpts.append({'pointer': pointer, 'content': deepcopy(value)})

    placement = request.get('placement') or {}
    target = placement.get('target_pointer') or '/body_markdown'
    if target == '/body_markdown' or not _top_item(content, target)[0]:
        add('/body_markdown', _body_excerpt(content, placement.get('anchor_text')))
    else:
        add(*_top_item(content, target))
    dependencies = list(request.get('dependency_paths') or [])
    dependencies.extend(ref for ref in request.get('source_refs') or []
                        if isinstance(ref, dict) and ref.get('kind') == 'approved_content')
    for dep in dependencies:
        pointer = dep.get('pointer') if isinstance(dep, dict) else dep
        if pointer == '/body_markdown':
            add('/body_markdown', _body_excerpt(content, placement.get('anchor_text')))
            continue
        add(*_top_item(content, pointer))
    plan = content.get('teaching_plan') or {}
    for collection, refs in (('goals', request.get('goal_refs') or []),
                             ('claims', request.get('claim_ids') or [])):
        for index, row in enumerate(plan.get(collection) or []):
            if isinstance(row, dict) and row.get('id') in refs:
                add(f'/teaching_plan/{collection}/{index}', row)
    # Same-unit blocks the excerpt explicitly links to (e.g. [[EXPLAIN:ID|…]]).
    while True:
        before = len(excerpts)
        linked = {ident for text in (str(e['content']) for e in excerpts)
                  for kind, ident in LINK.findall(text) if kind != 'CONCEPT'}
        for name in BLOCK_LISTS:
            for index, item in enumerate(content.get(name) or []):
                if isinstance(item, dict) and item.get('id') in linked:
                    add(f'/{name}/{index}', item)
        if len(excerpts) == before:
            break
    return excerpts


def referenced_catalog_entries(excerpts, approval):
    """Only catalog entries the excerpts link to; never the book-wide catalog."""
    catalog = (approval or {}).get('reference_catalog') or {}
    wanted = {ident for text in (str(e['content']) for e in excerpts) for _, ident in LINK.findall(text)}
    entries = [entry for entry in catalog.get('entries') or [] if isinstance(entry, dict)]
    while True:
        before = len(wanted)
        for entry in entries:
            if entry.get('id') in wanted:
                wanted.update(ident for _, ident in LINK.findall(str(entry)))
        if len(wanted) == before:
            return [deepcopy(entry) for entry in entries if entry.get('id') in wanted]


def approval_binding(approval):
    """Identity hashes only; the full catalog stays with the host for validation."""
    return {key: deepcopy(value) for key, value in (approval or {}).items() if key != 'reference_catalog'}


def focused_media_context(content, approval, request):
    excerpts = related_excerpts(content, request)
    return {'section_outline': section_outline(content),
            'related_excerpts': excerpts,
            'referenced_entries': referenced_catalog_entries(excerpts, approval),
            'approval_binding': approval_binding(approval)}


def generation_input(content, approval, request):
    """Return the entire versioned, JSON-compatible maker/worker lesson input."""
    focused = focused_media_context(content, approval, request)
    refs = {row.get('model_id') for row in request.get('math_model_refs') or [] if isinstance(row, dict)}
    # Frozen author requests may name models before host digest binding exists.
    refs.update(request.get('math_model_ids') or [])
    refs.update(row.get('model_id') for row in request.get('object_refs') or [] if isinstance(row, dict))
    projected_request = generation_request(request)
    def resolvable(pointer):
        return bool(pointer) and resolve_json_pointer(content, pointer)[0]
    # A frozen-mode malformed or legacy source may not resolve. Its receipt is
    # retained conservatively until its actual source value can be projected.
    for raw, projected in zip(request.get('source_refs') or [], projected_request.get('source_refs') or []):
        if (isinstance(raw, dict) and raw.get('kind') == 'approved_content'
                and not resolvable(raw.get('pointer'))):
            projected.update(deepcopy(raw))
    for raw, projected in zip(request.get('dependency_paths') or [], projected_request.get('dependency_paths') or []):
        if isinstance(raw, dict) and not resolvable(raw.get('pointer')):
            projected.update(deepcopy(raw))
    return {'schema_version': GENERATION_INPUT_VERSION,
            'review_mode': current_review_mode(),
            'request': projected_request,
            'approved_content': {key: focused[key] for key in
                                 ('section_outline', 'related_excerpts', 'referenced_entries')},
            'approved_models': [deepcopy(model) for model in content.get('math_models') or []
                                if isinstance(model, dict) and model.get('model_id') in refs]}
