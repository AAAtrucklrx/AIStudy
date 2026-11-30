"""Strict author envelope with persistent, bounded local correction authority."""
from __future__ import annotations
from copy import deepcopy
from .content_contracts import as_dict
from .source_context import SourceContext
from .prompt import build_content_messages, content_schema_example
from .generation_corrections import run_local_generation
from .json_only import normalize_author_output

# Compatibility name for callers inspecting the example; this is now valid V4.
CONTENT_SCHEMA = content_schema_example()


def _validate_author_output(raw, source):
    authored = normalize_author_output(raw, source)
    from .concept_corrections import correction_shape_errors
    warnings = correction_shape_errors(authored['content'], as_dict(source))
    if warnings:
        authored['correction_warnings'] = [row['detail'] for row in warnings]
    return authored


def generate_content(context, policy, client, response_sink=None, *, interaction_capabilities=None,
                     correction_journal=None, max_corrections=2, previous_rejection=None,
                     available_theorem_names=None, available_theorem_explanations=None):
    source=SourceContext.model_validate(as_dict(context))
    prompt_context=as_dict(context)
    if interaction_capabilities is not None:
        prompt_context={**prompt_context,'interaction_capabilities':deepcopy(interaction_capabilities)}
    if available_theorem_names is not None:
        prompt_context['available_theorem_names'] = deepcopy(available_theorem_names)
    # Only older frozen requests use the full material field.
    if available_theorem_explanations is not None:
        prompt_context['available_theorem_explanations'] = deepcopy(available_theorem_explanations)
    if previous_rejection:
        prompt_context['previous_rejection']=deepcopy(previous_rejection)
    messages=build_content_messages('author',prompt_context,policy)
    return run_local_generation(messages, client, lambda raw: _validate_author_output(raw, source),
        tag=f'content-author:{source.unit_id}', correction_tag=f'content-structure-repair:{source.unit_id}',
        response_sink=response_sink, correction_journal=correction_journal,
        max_corrections=max_corrections, correction_guard=False)
