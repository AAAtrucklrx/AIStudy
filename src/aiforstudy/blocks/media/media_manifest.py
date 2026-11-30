"""Byte-verifiable per-request result ledger and media-only approval."""
from ..content.content_contracts import JsonRecord
from ...core.review_mode import unreviewed


class MediaApprovalV2(JsonRecord):
    """Host-issued receipt binding content, requested criteria and media evidence."""
    pass


def validate_manifest(requirements,manifest):
    from ..content.json_only import media_request_rows
    media_request_rows(manifest)
    return {**unreviewed(),'ok':None,'decision':'unverified','issues':[],'problems':[],'skipped':True}


def approve_media(requirements,manifest,content_approval):
    return None,validate_manifest(requirements,manifest)
