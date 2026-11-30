"""The workspace review switch, pinned with a context override for each run."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from ..errors import ConfigError
from .jsonio import read_json

_override = ContextVar('aiforstudy_review_enabled', default=None)


def review_enabled(workspace=None) -> bool:
    enabled = _override.get()
    if enabled is not None:
        return enabled
    if workspace is None:
        from .workspace import find_workspace
        try:
            workspace = find_workspace()
        except ConfigError:
            return True
    root = Path(workspace if isinstance(workspace, (str, Path)) else workspace.root)
    path = root / 'config/review_mode.json'
    if not path.is_file():
        return True
    config = read_json(path)
    if not isinstance(config, dict) or set(config) != {'review'} or type(config['review']) is not bool:
        raise ConfigError('config/review_mode.json requires a boolean "review"')
    return config['review']


@contextmanager
def review_override(enabled: bool):
    if type(enabled) is not bool:
        raise ConfigError("review override must be a boolean")
    token = _override.set(enabled)
    try:
        yield
    finally:
        _override.reset(token)


def unreviewed():
    return {'status': 'unverified', 'review_status': 'not_run', 'reasons': ['本阶段未执行实质审核。']}
