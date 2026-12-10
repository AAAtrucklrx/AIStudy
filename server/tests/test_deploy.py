"""Planning a deployment must work offline, including the no-argument invocation."""
import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("args", [[], ["--dry-run"]])
def test_deployment_plan_never_contacts_a_host(tmp_path, args):
    marker = tmp_path / "network-called"
    for name in ("ssh", "rsync", "scp", "curl"):
        command = tmp_path / name
        command.write_text('#!/bin/sh\ntouch "$STARRY_TEST_MARKER"\nexit 1\n')
        command.chmod(0o755)
    script = Path(__file__).resolve().parents[1] / "deploy/deploy.sh"
    env = {**os.environ, "PATH": str(tmp_path) + ":" + os.environ["PATH"],
           "DEPLOY_HOST": "example.invalid", "DEPLOY_USER": "operator",
           "STARRY_TEST_MARKER": str(marker)}
    result = subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "operator@example.invalid" in result.stdout
    assert not marker.exists()
