"""Portable media file boundaries shared by all consuming stages."""
from pathlib import Path
from contextlib import contextmanager
from contextvars import ContextVar
import stat

from .digest import digest_file
from ..errors import ContractError

INVALID_PATH_SEGMENTS = frozenset({'', '.', '..'})


def safe_relative_path(value):
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and not any(c in value for c in ('\\', ':', '\x00'))
            and not value.startswith('/')
            and not any(part in INVALID_PATH_SEGMENTS for part in value.split('/')))


def local_resource_file(root, relative, *, nonempty=False):
    """Resolve one regular file, refusing links in every relative path component."""
    if not safe_relative_path(relative):
        raise ContractError('unsafe media resource path: ' + str(relative))
    base=Path(root).resolve()
    path=base
    for part in relative.split('/'):
        path=path/part
        if path.is_symlink():
            raise ContractError('media resources cannot be symlinks: ' + relative)
    try:
        info=path.stat()
        if (not path.resolve().is_relative_to(base) or not stat.S_ISREG(info.st_mode)
                or nonempty and info.st_size == 0):
            raise ContractError('media resource is empty or not a regular file: ' + relative)
    except OSError as exc:
        raise ContractError('media resource is missing: ' + relative) from exc
    return path


def verified_resource_file(root, resource):
    if not isinstance(resource, dict):
        raise ContractError('media resource descriptor must be an object')
    path=local_resource_file(root,resource.get('relative_path'))
    size=resource.get('bytes')
    if (digest_file(path) != resource.get('sha256')
            or 'bytes' in resource and (type(size) is not int or size != path.stat().st_size)):
        raise ContractError('invalid media resource bytes/hash: ' + resource['relative_path'])
    return path


_CURRENT_RUN_ROOT = ContextVar('aiforstudy_resource_run_root', default=None)


def set_current_run_root(path):
    """Compatibility setter for callers with an explicit context lifetime."""
    _CURRENT_RUN_ROOT.set(Path(path).resolve() if path else None)


@contextmanager
def resource_run_root(path):
    """Runner scopes this binding; its existing copy_context dispatch propagates it."""
    token = _CURRENT_RUN_ROOT.set(Path(path).resolve())
    try:
        yield
    finally:
        _CURRENT_RUN_ROOT.reset(token)


def relocated_source_dir(source_dir, resources=(), *, run_root=None):
    """Resolve a recorded media directory against the current run.

    A bound run never reads an old run's absolute path, even when it still exists.
    Missing/corrupt local bytes remain local so the existing verifier/executor can
    diagnose or restore them. Directory resolution is not evidence of intact
    resources: consumers must still use their existing SHA/file checks.
    """
    raw = str(source_dir or '')
    root = Path(run_root).resolve() if run_root else _CURRENT_RUN_ROOT.get()
    path = Path(raw)
    if root is None:
        return path
    if not raw:
        raise ContractError('media source_dir is missing')
    if not path.is_absolute():
        if not safe_relative_path(raw):
            raise ContractError('media source_dir escapes run')
        candidate = (root / path).resolve()
        if not candidate.is_relative_to(root):
            raise ContractError('media source_dir escapes run')
        return candidate
    if path.resolve().is_relative_to(root):
        return path.resolve()
    candidates = []
    for index in reversed(range(len(path.parts))):
        if path.parts[index] != 'work':
            continue
        candidate = root.joinpath(*path.parts[index:]).resolve()
        if not candidate.is_relative_to(root):
            raise ContractError('media source_dir escapes run')
        candidates.append(candidate)
        try:
            for resource in resources or ():
                verified_resource_file(candidate, resource)
        except (ContractError, OSError):
            continue
        return candidate
    if len(candidates) == 1:
        return candidates[0]
    raise ContractError('media source_dir cannot be bound to current run')
