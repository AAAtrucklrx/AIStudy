"""Dependency references are anchored to a selected workspace, never an incidental cwd."""
from pathlib import Path


def dependency_path(value, workspace_root=None):
    path = Path(value).expanduser()
    if not path.is_absolute():
        if workspace_root is None:
            from ..core.workspace import find_workspace
            workspace_root = find_workspace()
        path = Path(workspace_root).absolute() / path
    # Keep a venv's bin/python symlink: resolving it loses the venv entrypoint.
    return path.absolute()


def manim_scratch_path(workspace_root, render_config, explicit=None):
    """Use one configured scratch environment for preflight and actual rendering."""
    import os
    env_name = str(render_config.get("scratch_env") or "AIFORSTUDY_MANIM_SCRATCH")
    return dependency_path(explicit or os.environ.get(env_name) or ".cache/manim", workspace_root)
