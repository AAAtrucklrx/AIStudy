"""Rewrite the previous complete draft against the current blocking issues."""

from .generation import _validate_author_output
from .generation_corrections import run_local_generation
from .prompt import build_content_messages
from .source_context import SourceContext


def repair_content(content, context, author_media, issues, policy, client, *, journal, response_sink):
    messages = build_content_messages('repair', {
        'content': content, 'source_context': context, 'author_media': author_media, 'issues': issues,
    }, policy)
    unit = context['unit_id']
    return run_local_generation(messages, client,
        lambda raw: _validate_author_output(raw, SourceContext.model_validate(context)),
        tag=f'content-repair:{unit}', correction_tag=f'content-repair-correction:{unit}',
        correction_journal=journal, response_sink=response_sink, correction_guard=False)
