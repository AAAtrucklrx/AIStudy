"""Graph 5 source-bound content, criterion review and immutable host receipts."""

from __future__ import annotations
import re
from copy import deepcopy
from pathlib import Path
from ..blocks.content.content_contracts import content_digest, as_dict, parse_content
from ..blocks.content.content_policy import (
    load_content_policy,
)
from ..blocks.content.generation import generate_content
from ..blocks.content.review_outcome import content_identity
from ..contracts.artifact import ArtifactRef
from ..contracts.stage import StageResult
from ..contracts.enums import QualityState
from ..contracts.review import REVIEW_PASSED, review_result
from ..core.digest import digest_file, digest_of
from ..core.jsonio import read_json, read_json_soft, write_json_atomic
from ..core.review_mode import unreviewed, review_enabled
from ..errors import CapabilityError, ContractError
from .services import reraise_control_error

VERSION = "content-local-review-1"


def _t():
    from . import stage_io

    return stage_io


def _root(ctx):
    return _t()._store_root(ctx) / "products"


def _unit(ctx):
    value = str(ctx.node.scope_key)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", value) or value in (".", ".."):
        raise ContractError("invalid content unit path")
    return value


def _theorem_names(explanations):
    return list(dict.fromkeys(row['name'] for row in explanations or []
        if isinstance(row, dict) and isinstance(row.get('name'), str) and row['name'].strip()))


def _available_theorem_names(ctx, context):
    from ..blocks.content.theorem_index import available_theorem_explanations
    order = [unit['unit_id'] for unit in context['chapters'].get('lesson_units', [])
             if unit.get('unit_id')]
    return _theorem_names(available_theorem_explanations(
        _root(ctx).parent.parent, _unit(ctx), unit_order=order))


def _concept_index_file(ctx):
    """Use this run's merged identities; old parse-only callers remain readable."""
    if getattr(getattr(ctx, 'services', None), 'store', None) is not None:
        product = _root(ctx) / 'concepts' / 'concepts.json'
        if product.is_file():
            return product.resolve()
    return (Path(ctx.context.parse) / 'concepts.json').resolve()


def _collect_source(ctx):
    T = _t()
    unit_id = _unit(ctx)
    unit = T._unit_definition(ctx, unit_id)
    if not unit:
        raise ContractError("missing frozen unit " + unit_id)
    parse = Path(ctx.context.parse).resolve()
    source = (parse / str(unit.get("original_text") or "")).resolve()
    if not source.is_relative_to(parse) or not source.is_file():
        raise ContractError("missing or unsafe textbook source")
    source_text = source.read_text(encoding="utf-8")
    chapters = read_json_soft(parse / "chapters.json") or {}
    concept_file = _concept_index_file(ctx)
    concept_document = read_json_soft(concept_file) or {}
    concepts = concept_document.get('payload', concept_document)
    rows = concepts.get("concepts") or concepts.get("items") or []
    projected = []
    required = []
    for row in rows:
        if not isinstance(row, dict):
            raise ContractError("frozen concept index contains a non-object")
        occurrences = row.get("occurrences") or []
        introduced = next(
            (o.get("unit_key") or o.get("unit_id") for o in occurrences
             if o.get("role") == "introduced" and (o.get("unit_key") or o.get("unit_id"))),
            None,
        )
        owner = row.get('ownership_unit')
        if owner == '<unknown>':
            owner = None
        first = (
            owner
            or row.get("introduced_in")
            or row.get("first_unit")
            or row.get("unit_id")
            or introduced
            or next((o.get("unit_key") or o.get("unit_id") for o in occurrences
                     if o.get("unit_key") or o.get("unit_id")), None)
        )
        item = {
            key: deepcopy(row[key])
            for key in ("id", "name", "type", "kind")
            if key in row
        }
        item["first_unit"] = first
        item["role_here"] = "introduced" if first == unit_id else "reused"
        # A frozen cross-unit reference needs its actual definition. Keeping the
        # catalog complete does not introduce its obligations into this unit:
        # derive_source_obligations still selects first_unit/introduced only.
        for key in ("formal", "definition", "conditions", "source_refs", "source_parts"):
            if key in row:
                item[key] = deepcopy(row[key])
        projected.append(item)
        if first == unit_id:
            required.append(item)
    # The full catalog includes identity and definition, not a prefix sample.
    # Full raw source bytes remain frozen through source_inputs digests.
    catalog = {
        key: deepcopy(chapters[key])
        for key in ("book", "toc", "tree", "nodes")
        if key in chapters
    }
    catalog["lesson_units"] = [
        {
            key: deepcopy(u[key])
            for key in ("unit_id", "title", "anchor", "chapter", "section", "parent_id")
            if key in u
        }
        for u in chapters.get("lesson_units") or []
    ]
    source_inputs = {"textbook": digest_file(source)}
    for filename in (
        "chapters.json",
        "notation.json",
        "book.json",
        "toc.json",
    ):
        path = parse / filename
        if path.is_file():
            source_inputs[filename] = digest_file(path)
    if concept_file.is_file():
        # The selected merged product is an input, not the unused legacy table.
        concept_key = 'concepts.json' if concept_file == parse / 'concepts.json' else str(concept_file)
        source_inputs[concept_key] = digest_file(concept_file)
    from ..core.video_evidence import frozen_video_evidence, load_attached_videos
    try:
        videos = frozen_video_evidence(parse, book_id=ctx.context.book_id, unit_id=unit_id)
        for video_unit, bundle, manifest in load_attached_videos(parse, book_id=ctx.context.book_id):
            if video_unit == unit_id:
                for path in [bundle/'manifest.json', *(bundle / row['path'] for row in manifest['files'])]:
                    source_inputs[str(path.relative_to(parse))] = digest_file(path)
                source_inputs['video-evidence/current.json'] = digest_file(parse/'video-evidence/current.json')
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise ContractError('invalid attached video evidence: ' + str(exc)) from exc
    context = {
        "video_evidence": videos,
        "book_id": ctx.context.book_id,
        "unit_id": unit_id,
        "unit": unit,
        "source_text": source_text,
        "original_text": unit["original_text"],
        "original_sha256": digest_file(source),
        "chapters": catalog,
        "concept_index": {"concepts": projected},
        "source_inputs": source_inputs,
    }
    for filename in ("notation.json", "book.json"):
        payload = read_json_soft(parse / filename)
        if payload:
            context[filename] = payload
    context["source_context_hash"] = content_digest(
        {
            "book_id": ctx.context.book_id,
            "unit_id": unit_id,
            "source_inputs": source_inputs,
            "unit": unit,
        }
    )
    context["concept_ids"] = [str(r.get("id")) for r in projected]
    context["required_concepts"] = required
    from ..blocks.content.source_context import extract_source_examples
    context["source_examples"] = extract_source_examples(source_text)
    return context


def _structural_context(ctx):
    from ..blocks.content.source_context import source_context_from_frozen
    from ..blocks.content.content_policy import load_learner_profile
    return source_context_from_frozen(_collect_source(ctx), learner_profile=load_learner_profile())


def _frozen_context(ctx):
    """Keep a published draft's exact source; new writing uses reviewed corrections."""
    from ..blocks.content.concept_corrections import load_corrections, overlay_context
    source = _structural_context(ctx).as_dict()
    head = read_json_soft(_root(ctx)/'content'/_unit(ctx)/'current.json') or {}
    if head:
        if head.get('source_context_ref'):
            ref = ArtifactRef.from_dict(head['source_context_ref'])
            expected = (_root(ctx)/'content'/_unit(ctx)/'source-contexts').resolve()
            if Path(ref.path).resolve().parent != expected:
                raise ContractError('source context snapshot outside content store')
            ref.verify()
            frozen = read_json(ref.path)
            # Preserve actual textbook/index drift detection; only run-local
            # concept revisions are intentionally independent of the old source.
            if (frozen.get('source_inputs') == source.get('source_inputs')
                    and frozen.get('learner_profile') == source.get('learner_profile')):
                return frozen
        return source  # Old heads remain readable without fabricating a snapshot.
    return overlay_context(source, load_corrections(_root(ctx)))


def _artifact(ctx, path, kind, dependency):
    return ArtifactRef(
        book_id=ctx.context.book_id,
        kind=kind,
        logical_key=f"{ctx.node.stage}:{_unit(ctx)}/{Path(path).resolve().relative_to(_root(ctx).resolve()).as_posix()}",
        path=Path(path),
        schema_version="4.0" if kind == "lesson.content" else "1.0",
        producer_stage=ctx.node.stage,
        producer_version=VERSION,
        dependency_digest=dependency,
    ).with_content()


def _author_generation_artifacts(ctx):
    base = _root(ctx) / 'content' / _unit(ctx)
    paths = sorted((base / 'responses').glob('*.json'))
    paths.extend(sorted((base / 'host_derivations').glob('*.json')))
    paths.extend(sorted((base / 'authoring').rglob('*.json')))
    kinds={'responses':'lesson.response','host_derivations':'content.host_derivation'}
    return tuple(_artifact(ctx,path,kinds.get(path.parent.name,'lesson.correction_journal'),digest_file(path))
                 for path in paths)


def _publish_revision(ctx, content, context, *, author_media, author_response_hash):
    from ..blocks.content.json_only import normalize_content
    from ..blocks.media.author_requirements import bind_author_requirements

    unit = _unit(ctx)
    base = _root(ctx) / 'content' / unit
    old = read_json_soft(base / 'current.json') or {}
    revision = int(old.get('content_revision') or 0) + 1
    path = base / 'revisions' / f'{revision:06d}.json'
    frozen = normalize_content(content, context)
    frozen['revision'] = revision
    parse_content(frozen)
    media = bind_author_requirements(author_media, frozen, author_response_hash=author_response_hash)
    media_path=_root(ctx)/'author_media'/unit/'revisions'/f'{revision:06d}.json'
    # A crash may leave either immutable file before the atomic head commit.
    # Reuse only byte-equivalent unpublished values; never overwrite a revision.
    for target,value in ((path,frozen),(media_path,media)):
        if target.exists() and (value is None or read_json(target)!=value):
            raise ContractError('immutable unpublished revision differs from retry: '+str(target))
    if not path.exists(): write_json_atomic(path, frozen)
    ref = _artifact(ctx, path, "lesson.content", context["source_context_hash"])
    source_path = base/'source-contexts'/(content_digest(context).split(':')[-1]+'.json')
    if not source_path.exists():
        write_json_atomic(source_path, context)
    elif read_json(source_path) != context:
        raise ContractError('immutable source context differs from stored snapshot')
    source_ref = _artifact(ctx, source_path, 'content.source_context', context['source_context_hash'])
    head = {
        "schema_version": "ContentHeadV1",
        "book_id": ctx.context.book_id,
        "unit_id": unit,
        "content_revision": revision,
        "content_hash": content_digest(frozen),
        "content_ref": ref.as_dict(),
        "source_context_hash": context["source_context_hash"],
        "source_context_ref":source_ref.as_dict(),
        "policy_digest": load_content_policy(context["learner_profile"]).digest,
        "author_media_status": "missing",
    }
    media_refs=()
    if media is not None:
        if not media_path.exists(): write_json_atomic(media_path,media)
        media_ref=_artifact(ctx,media_path,'lesson.author_media',content_digest(frozen))
        head.update(author_media_ref=media_ref.as_dict(),author_media_hash=content_digest(media),author_media_status=media['status'])
        media_refs=(media_ref,)
    write_json_atomic(base / "current.json", head)
    head_ref = _artifact(
        ctx, base / "current.json", "lesson.content_head", content_digest(head)
    )
    return frozen, head, (ref, source_ref, *media_refs, head_ref)


def load_author_media(ctx,content,*,allow_stale=False):
    from ..blocks.media.author_requirements import validate_author_artifact
    head=read_json(_root(ctx)/'content'/_unit(ctx)/'current.json')
    if not head.get('author_media_ref'):
        from ..blocks.media.author_requirements import bind_author_requirements
        return bind_author_requirements({'decisions': [], 'requests': []}, content,
            author_response_hash='')
    ref=ArtifactRef.from_dict(head['author_media_ref'])
    expected=(_root(ctx)/'author_media'/_unit(ctx)/'revisions'/f"{int(head['content_revision']):06d}.json").resolve()
    if Path(ref.path).resolve()!=expected: raise ContractError('author media head outside immutable revision store')
    ref.verify(); record=read_json(ref.path)
    if head.get('author_media_hash')!=content_digest(record): raise ContractError('author media head hash mismatch')
    if record.get('status') == 'deferred':
        from ..blocks.media.author_requirements import bind_author_requirements
        try:
            record=bind_author_requirements(record['requirements'],content,
                author_response_hash=record['author_response_hash'],
                previous=record.get('deferred_previous'),allow_stale=True)
        except ContractError as exc:
            record={**record,'status':'stale','errors':[{'request_key':'',
                'code':'AUTHOR_MEDIA_BINDING','message':str(exc)}]}
    return validate_author_artifact(record,content,allow_stale=allow_stale)


def load_content(ctx, approved=False):
    head_path = _root(ctx) / "content" / _unit(ctx) / "current.json"
    if not head_path.is_file():
        raise ContractError("missing current content revision")
    head = read_json(head_path)
    ref = ArtifactRef.from_dict(head.get("content_ref") or {})
    expected = (
        _root(ctx)
        / "content"
        / _unit(ctx)
        / "revisions"
        / f"{int(head.get('content_revision') or 0):06d}.json"
    ).resolve()
    if Path(ref.path).resolve() != expected:
        raise ContractError("content head outside immutable revision store")
    ref.verify()
    content = read_json(ref.path)
    parse_content(content)
    if (
        content_digest(content) != head.get("content_hash")
        or content.get("unit_id") != _unit(ctx)
        or content.get("book_id") != ctx.context.book_id
    ):
        raise ContractError("content head hash/book/unit mismatch")
    return content, {}


def _merge_balanced_media(previous, revised):
    """Keep existing request order while applying the author's supplied changes.

    No binding, coverage or changed-field gate is restored. Partial additions
    cannot silently remove earlier media, and original responses remain in the
    generation journal for the next substantive review.
    """
    from ..blocks.content.json_only import normalize_media_requirements
    before = normalize_media_requirements(previous)
    # Apply supplied fields before defaults, otherwise a caption-only update
    # would acquire kind=image and erase an existing animation's steps.
    after = deepcopy(revised) if isinstance(revised, dict) else normalize_media_requirements(revised)
    result = {**before, **after}
    for field, key in (('requests', 'request_key'), ('decisions', 'target_id')):
        rows = deepcopy(before.get(field)) if isinstance(before.get(field), list) else []
        positions = {row[key]: index for index, row in enumerate(rows)
                     if isinstance(row, dict) and isinstance(row.get(key), str)}
        for row in after.get(field) if isinstance(after.get(field), list) else []:
            identity = row.get(key) if isinstance(row, dict) else None
            if isinstance(identity, str) and identity in positions:
                rows[positions[identity]] = {**rows[positions[identity]], **deepcopy(row)}
            else:
                if isinstance(identity, str):
                    positions[identity] = len(rows)
                rows.append(deepcopy(row))
        result[field] = rows
    return normalize_media_requirements(result)

def _structure_blocked_units(ctx):
    """用户 2026-10-20 定：原文归属有歧义的单元只拦它自己（结构阶段记在 blocked_units）。"""
    path = _root(ctx) / 'structure' / 'structure.json'
    return set(((read_json_soft(path) or {}).get('payload') or {}).get('blocked_units') or ())


def _spent_content_rounds(ctx, journal_dir):
    # Earlier authoring identities and pre-local-loop rounds still consume this unit’s allowance.
    earlier = sum(path.parent != journal_dir for path in journal_dir.parent.glob('*/repair-*.json'))
    state = read_json_soft(_root(ctx).parent.parent / 'state.json') or {}
    historical = (state.get('repair_states') or {}).get(_unit(ctx), {})
    rounds = (historical.get('content_rounds_by_artifact') or {}).get('lesson:' + _unit(ctx), 0)
    return earlier + rounds


def _review_content_loop(ctx, authored, context, policy, client, *, journal_dir, theorem_names,
                         response_sink, author_response_hash, published, spent_rounds):
    from ..blocks.content.concept_corrections import (
        correction_listing, overlay_context, proposed_corrections, publish_corrections,
    )
    from ..blocks.content.repair import repair_content
    from ..blocks.content.review import review_content
    from .gateway_client import model_role_identity

    content, media = authored['content'], authored.get('media_requirements')
    if not review_enabled():
        return content, media, context, unreviewed(), {}, author_response_hash

    reviewer, _ = _t()._gateway_client(ctx, role='text_judge', bucket='text_audit')
    if reviewer is None:
        raise CapabilityError('missing content review transport')
    existing = len(list(journal_dir.glob('repair-*.json')))
    max_rounds = max(existing, ctx.services.control.policy.content_repair_rounds_per_object - spent_rounds)
    judge = model_role_identity(ctx, 'text_judge')
    result, failure = unreviewed(), {}
    for attempt in range(max_rounds + 1):
        ctx.services.cancel.checkpoint()
        ctx.services.control.check()
        if attempt:
            path = journal_dir / f'repair-{attempt}.json'
            try:
                revised = repair_content(content, context, media, result['issues'], policy, client,
                    journal=path, response_sink=response_sink)
            except Exception as exc:
                reraise_control_error(exc)
                result['rounds'] = spent_rounds + attempt
                failure = {'reason': f'正文返修未完成：{exc}'}
                break
            candidate = revised['content']
            candidate_media = _merge_balanced_media(media, revised['media_requirements']) if 'media_requirements' in revised else media
        else:
            candidate, candidate_media = content, media

        proposals, _ = proposed_corrections(candidate, context)
        reviewed_context = overlay_context(context, proposals)
        corrections = correction_listing(candidate, published, proposals, unit_id=_unit(ctx))
        identity = digest_of([VERSION, candidate, candidate_media, reviewed_context, judge, corrections])[7:]
        try:
            report = review_content(candidate, {}, reviewed_context, (), None, reviewer,
                correction_journal=journal_dir / f'review-{attempt}-{identity}.json',
                author_media=candidate_media, available_theorem_names=theorem_names,
                issues=result['issues'], shared_concept_corrections=corrections).as_dict()
        except Exception as exc:
            reraise_control_error(exc)
            result['rounds'] = spent_rounds + attempt
            failure = {'reason': f'正文审核未完成：{exc}'}
            if result['status'] == 'skipped':
                result = review_result('skipped', [{'message': failure['reason']}], rounds=spent_rounds + attempt)
            break
        result = {**report, 'rounds': spent_rounds + attempt}
        content, media = candidate, candidate_media
        if attempt and 'media_requirements' in revised:
            author_response_hash = content_digest({'response': read_json(path)['attempts'][-1]['response']})
        if result['status'] != 'fail':
            publish_corrections(_root(ctx), proposals, content=content, reviewed_context=reviewed_context, report=result)
            context = reviewed_context
            break
    return content, media, context, result, failure, author_response_hash


def lesson_stage(ctx):
    ctx.services.cancel.checkpoint()
    if _unit(ctx) in _structure_blocked_units(ctx):
        return StageResult.blocked(ctx.node.stage, f'{_unit(ctx)} 的原文归属有未裁决歧义（见结构阶段产物）')
    T, unit = _t(), _unit(ctx)
    base = _root(ctx) / 'content' / unit
    try:
        from ..blocks.content.concept_corrections import load_corrections, overlay_context
        from ..blocks.content.json_only import normalize_author_output
        from ..blocks.content.prompt import build_content_messages
        from ..blocks.interaction.spec import source_interaction_capabilities
        from .gateway_client import model_role_identity
        from .interaction_runtime import interaction_runtime_inputs

        source = _structural_context(ctx).as_dict()
        policy = load_content_policy(source['learner_profile'])
        imported_path = _root(ctx) / 'imported_content' / f'{unit}.json'
        imported = imported_path.is_file()
        imported_data = read_json(imported_path) if imported else None
        interaction_caps = source_interaction_capabilities(source, **interaction_runtime_inputs(ctx))
        author_identity = digest_of([VERSION, source, imported_data, interaction_caps,
            model_role_identity(ctx, 'lesson'), build_content_messages('author', {}, policy)])[7:]
        journal_dir = base / 'authoring' / author_identity
        inputs_path = journal_dir / 'input.json'
        frozen = read_json(inputs_path) if inputs_path.exists() else None
        if frozen is None:
            published = load_corrections(_root(ctx))
            context = overlay_context(source, published)
            frozen = {'context': context, 'theorem_names': _available_theorem_names(ctx, context),
                      'published': published}
            write_json_atomic(inputs_path, frozen)
        context, theorem_names = frozen['context'], frozen['theorem_names']

        def preserve_response(data):
            path = base / 'responses' / (content_digest({'response': data})[7:] + '.json')
            if not path.exists():
                write_json_atomic(path, {'schema_version': 'ContentResponseV1', 'response': data})

        client, transport = (None, 'explicit-candidate-import') if imported else T._gateway_client(ctx, role='lesson', bucket='chapter')
        if imported:
            authored = normalize_author_output(imported_data.get('payload') or imported_data, context)
            author_response_hash = content_digest(imported_data)
        else:
            if client is None:
                raise CapabilityError('missing lesson model transport')
            journal = journal_dir / 'generation-journal.json'
            authored = generate_content(context, policy, client, preserve_response,
                interaction_capabilities=interaction_caps, correction_journal=journal, available_theorem_names=theorem_names)
            author_response_hash = content_digest({'response': read_json(journal)['attempts'][-1]['response']})
        if imported and review_enabled() and ctx.services.control.policy.content_repair_rounds_per_object:
            client, _ = T._gateway_client(ctx, role='lesson', bucket='chapter')

        content, media, context, review, failure, author_response_hash = _review_content_loop(
            ctx, authored, context, policy, client, journal_dir=journal_dir, theorem_names=theorem_names,
            response_sink=preserve_response, author_response_hash=author_response_hash,
            published=frozen['published'], spent_rounds=_spent_content_rounds(ctx, journal_dir))
        frozen, head, refs = _publish_revision(ctx, content, context,
            author_media=media, author_response_hash=author_response_hash)
        identity = content_identity(frozen, context['reference_catalog'], policy_digest=policy.digest)
        audit = {'unit_id': unit, 'content_hash': head['content_hash'], 'content_identity': identity,
            'source_context_hash': context['source_context_hash'], 'policy_digest': policy.digest,
            'review_outcome': review, 'review_enabled': review_enabled(), 'review_failure': failure}
        envelope = T._emit(ctx, name='lesson', kind='lesson.unit', file_type='LessonContentV4',
            payload={**head, 'content': frozen, 'content_identity': identity, 'policy_digest': policy.digest,
                'generated_policy_digest': head['policy_digest'], 'transport': transport, 'review': audit},
            inputs={'content': head['content_hash'], 'source': context['source_context_hash'], 'policy': policy.digest},
            path=_root(ctx) / 'lesson' / f'{unit}.json')
        files = tuple(str(Path(ctx.context.parse) / name) for name in context['source_inputs'] if name != 'textbook')
        if 'video-evidence/current.json' not in context['source_inputs']:
            files += (str(Path(ctx.context.parse) / 'video-evidence/current.json'),)
        return StageResult.ok(ctx.node.stage, outputs=(*refs, envelope, *_author_generation_artifacts(ctx)),
            findings=[{'code': 'REVIEW_INCOMPLETE', 'why': failure['reason']}] if failure else [],
            input_files=files + (str(Path(ctx.context.parse) / context['original_text']), str(imported_path)))
    except Exception as exc:
        reraise_control_error(exc)
        return StageResult.blocked(ctx.node.stage, f'content author blocked: {type(exc).__name__}: {exc}',
            outputs=_author_generation_artifacts(ctx))


def text_audit_stage(ctx):
    """Publish the finished lesson's review at the existing graph entry point."""
    ctx.services.cancel.checkpoint()
    T, unit = _t(), _unit(ctx)
    lesson_path = _root(ctx) / 'lesson' / f'{unit}.json'
    lesson = read_json(lesson_path)['payload']
    payload = lesson['review']
    result = payload['review_outcome']
    ref = T._emit(ctx, name='text_audit', kind='audit.text', file_type='ContentAuditV2', payload=payload,
        inputs={'content': payload['content_hash'], 'review_enabled': payload['review_enabled']},
        path=_root(ctx) / 'text_audit' / f'{unit}.json')
    if result['status'] == 'fail':
        return StageResult.failed(ctx.node.stage, '；'.join(issue['message'] for issue in result['issues']),
            outputs=(ref,), quality_state=QualityState.REJECTED)
    quality = QualityState.ACCEPTED if result['status'] in REVIEW_PASSED else (
        QualityState.NEEDS_REVIEW if payload['review_enabled'] else QualityState.NOT_CHECKED)
    return StageResult.ok(ctx.node.stage, outputs=(ref,), quality_state=quality, findings=result['warnings'])
