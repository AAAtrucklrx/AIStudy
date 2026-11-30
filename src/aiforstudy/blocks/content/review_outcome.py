"""Content identity, review evidence and displayability are separate contracts."""
from ...contracts.review import REVIEW_STATUSES, review_result
from ...core.digest import digest_of
from ...errors import ContractError
from .content_contracts import as_dict, content_digest, parse_content
from .reader_document import project_reader

def outcome(status, reasons=()):
    return review_result(status, [{'message': reason} for reason in reasons if reason])


def aggregate_outcomes(rows):
    rows = list(rows)
    statuses = {row.get('status') for row in rows}
    status = next((value for value in ('fail', 'skipped', 'warn', 'pass') if value in statuses), 'skipped')
    return review_result(status,
        [issue for row in rows for issue in row.get('issues', [])],
        warnings=[warning for row in rows for warning in row.get('warnings', [])],
        rounds=max((row.get('rounds', 0) for row in rows), default=0))


def inherit_outcome(own, upstream):
    return aggregate_outcomes([own, upstream])


def content_identity(content, reference_catalog, *, policy_digest):
    """Bind parseable immutable reader input; this deliberately grants no approval."""
    c = as_dict(content)
    parse_content(c)
    reader = project_reader(c, reference_catalog).as_dict()
    return {'schema_version': 'ContentIdentityV1', 'book_id': c.get('book_id'),
            'unit_id': c['unit_id'], 'content_hash': content_digest(c),
            'content_revision': c.get('revision'), 'source_context_hash': c.get('source_context_hash'),
            'reader_document_hash': digest_of(reader), 'reference_catalog': reader['reference_catalog'],
            'reference_catalog_hash': reader['reference_catalog_hash'], 'policy_digest': policy_digest}


def validate_content_identity(content, identity):
    if not isinstance(identity, dict) or identity.get('schema_version') != 'ContentIdentityV1':
        raise ContractError('current content identity required')
    expected = content_identity(content, identity.get('reference_catalog'),
                                policy_digest=identity.get('policy_digest'))
    if expected != identity or not identity.get('policy_digest'):
        raise ContractError('content identity differs from current reader/source binding')
    return True


def verify_content_audit(content, audit):
    """Reproduce a real receipt from its current source, math and criterion evidence."""
    from .content_approval import approve_content
    from .content_policy import load_content_policy
    from .review_document import build_review_document
    source=audit.get('source_context') or {}
    policy=load_content_policy(source.get('learner_profile'))
    approval=audit.get('approval') or {}
    document=build_review_document(content,source.get('reference_catalog'))
    expected=approve_content(content,document,audit.get('check_reports') or [],policy,
        source_context=source,math_report=audit.get('math_report'),
        book_id=content.get('book_id'),content_revision=approval.get('content_revision'),
        content_ref=approval.get('content_ref'),closed_ticket_ids=approval.get('closed_ticket_ids',[]),
        repair_authorities=audit.get('repair_authorities') or []).as_dict()
    if expected!=approval or document.as_dict()!=audit.get('review_document'):
        raise ContractError('content approval differs from actual current review evidence')
    return True


def media_outcome(row):
    summary = row.get('review_outcome') or {}
    if summary.get('status') in REVIEW_STATUSES:
        return summary
    if not row.get('resources'):
        return outcome('fail', [row.get('reason') or '缺可展示资源'])
    return outcome('skipped', ['尚无当前画面审核结果'])
