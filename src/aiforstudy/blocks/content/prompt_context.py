"""A compact model view of frozen sources; never changes the stored source record."""
from __future__ import annotations

from copy import deepcopy
import json


CONTEXT_NOTES = (
    '输入资料按需展开，冻结来源与身份未改。source_text 是完整本节原文；'
    '某个资料字段若为 {"$text_ref":路径,"start":起点,"end":终点}，'
    '表示引用本次 user JSON 中该路径字符串的指定片段，字符从0起、左闭右开；'
    '没有 start/end 则引用完整字符串。这是完整原文的无损定位，不是省略或缺失证据。'
    '若 source_text 为 {"$source_lines":"/source_lines","join":""}，完整原文就是'
    'source_lines 各行 text 按顺序直接连接；该表直接展示从1起的原行号与完整原文，保留原换行。'
    '标注习题区时直接使用该表的 line，不需要按字符数推算行号。'
    'reference_catalog 的概念来自已通过审核的前文，包含真实 ID、名称和核心定义。'
    '这些输入定位对象不是输出字段；不要把 $text_ref 写进正文或教学输出。'
)

_TEXT_FIELDS = frozenset(('markdown', 'source_excerpt', 'quote', 'conclusion', 'statement', 'book_solution'))


def _pointer(parts):
    return '/' + '/'.join(str(p).replace('~', '~0').replace('/', '~1') for p in parts)


def compact_content_context(context):
    """Keep the candidate intact, retaining only needed detail from source indexes.

    References replace exact text only when shorter. Source offsets, IDs and
    original source hashes stay unchanged. Unknown fields on relevant records
    remain visible; the immutable SourceContext itself is never transformed.
    """
    result = deepcopy(context)
    source = result.get('source_context', result)
    if not isinstance(source, dict) or not isinstance(source.get('source_text'), str):
        return result, False
    original = deepcopy(source)
    prefix = ['frozen_context', 'source_context'] if 'source_context' in result else ['frozen_context']
    source_pointer = _pointer([*prefix, 'source_text'])
    source_text = source['source_text']
    canonical = {source_text: source_pointer} if source_text else {}

    def compact(value, path, field=''):
        if isinstance(value, dict):
            return {key: compact(item, [*path, key], key) for key, item in value.items()}
        if isinstance(value, list):
            return [compact(item, [*path, index], field) for index, item in enumerate(value)]
        if field not in _TEXT_FIELDS or not isinstance(value, str) or not value:
            return value
        reference = None
        if value in canonical:
            reference = {'$text_ref': canonical[value]}
        elif value in source_text:
            start = source_text.index(value)
            reference = {'$text_ref': source_pointer, 'start': start, 'end': start + len(value)}
        # Tiny literal definitions cost less and are easier to read than pointers.
        if reference is not None and len(json.dumps(reference, ensure_ascii=False)) < len(json.dumps(value, ensure_ascii=False)):
            return reference
        canonical.setdefault(value, _pointer(path))
        return value

    # Only source material is compacted. In a direct author envelope, feedback
    # can contain a previous response and must remain exactly as received.
    compacted = {key: compact(value, [*prefix, key], key)
                 if key in ('reference_catalog', 'source_examples', 'source_obligations')
                 else value for key, value in source.items()}
    if source is result:
        # Author context may also contain prompt-only names and rejection input.
        result = compacted
    else:
        result['source_context'] = compacted
    return result, compacted != original
