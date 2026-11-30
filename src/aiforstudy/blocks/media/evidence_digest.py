"""Canonical digests for media receipts, manifests and reader placements."""
from ...core.digest import digest_of


def validation_digest(report):
    return digest_of(report, check=False)


def manifest_digest(manifest):
    return digest_of(manifest, check=False)


def placements_digest(placements):
    return digest_of(placements, check=False)
