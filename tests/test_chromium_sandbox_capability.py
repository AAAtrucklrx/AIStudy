"""Exercise the real capability entry with a workspace-local Playwright double."""
import json
import shutil
from pathlib import Path

import pytest

from aiforstudy.core.workspace import Workspace
from aiforstudy.providers.capabilities import probe


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    workspace = Workspace(tmp_path)
    config_file = Path(__file__).resolve().parents[1] / "config/capabilities.json"
    config = json.loads(config_file.read_text(encoding="utf-8"))
    workspace.config.mkdir()
    (workspace.config / "capabilities.json").write_text(json.dumps({
        "sandboxes": {"chromium": config["sandboxes"]["chromium"]},
        "browser_acceptance": {**config["browser_acceptance"], "playwright_module": "playwright.cjs"},
    }), encoding="utf-8")
    (tmp_path / "playwright.cjs").write_text("""
const fs = require('node:fs');
const path = require('node:path');
exports.chromium = {launch: async options => {
  fs.writeFileSync(path.join(__dirname, 'launch.json'), JSON.stringify(options));
  const errorFile = path.join(__dirname, 'launch-error');
  if (fs.existsSync(errorFile)) throw new Error(fs.readFileSync(errorFile, 'utf8'));
  return {close: async () => fs.writeFileSync(path.join(__dirname, 'closed'), '')};
}};
""", encoding="utf-8")
    browser = tmp_path / "chrome"
    browser.write_text("#!/bin/sh\nexit 93\n", encoding="utf-8")
    browser.chmod(0o755)
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to execute the sandbox launch probe")
    monkeypatch.setenv("AIFS_BROWSER_NODE", node)
    monkeypatch.setenv("AIFS_BROWSER_EXECUTABLE", "chrome")
    monkeypatch.delenv("AIFS_PLAYWRIGHT_MODULE", raising=False)
    return workspace


@pytest.mark.parametrize("legacy_config", [False, True], ids=["current-config", "legacy-config"])
def test_probe_launches_and_closes_sandboxed_chromium(workspace, legacy_config):
    if legacy_config:
        (workspace.config / "capabilities.json").write_text(json.dumps({
            "browser_acceptance": {"requires": ["bin:node", "bin:npm"], "playwright_module": "playwright.cjs"},
        }), encoding="utf-8")
    cap = probe(workspace).by_name()["sandbox:chromium"]
    assert cap.available, cap.detail
    launch = json.loads((workspace.root / "launch.json").read_text(encoding="utf-8"))
    assert launch["executablePath"] == str(workspace.root / "chrome")
    assert launch["headless"] is True
    assert launch["chromiumSandbox"] is True
    assert "--no-sandbox" not in launch.get("args", [])
    assert (workspace.root / "closed").is_file()


def test_explicit_missing_browser_is_unavailable(workspace, monkeypatch):
    monkeypatch.setenv("AIFS_BROWSER_EXECUTABLE", "missing-chrome")
    cap = probe(workspace).by_name()["sandbox:chromium"]
    assert not cap.available
    assert "chromium" in cap.detail.lower()
    assert not (workspace.root / "launch.json").exists()


def test_zero_exit_without_browser_close_receipt_is_unavailable(workspace, monkeypatch):
    noop = workspace.root / "noop"
    noop.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    noop.chmod(0o755)
    monkeypatch.setenv("AIFS_BROWSER_NODE", str(noop))
    cap = probe(workspace).by_name()["sandbox:chromium"]
    assert not cap.available
    assert "AIFS_BROWSER_NODE" in cap.detail
    assert not (workspace.root / "closed").exists()


@pytest.mark.parametrize("error", [
    "browserType.launch: Target closed\n[err] No usable sandbox!",
    "Chromium sandboxing failed!\nLaunch Chromium without sandbox using 'chromiumSandbox: false' option",
], ids=["chromium-stderr", "playwright-rewritten-message"])
def test_unusable_sandbox_reports_apparmor_userns_guidance(workspace, error):
    (workspace.root / "launch-error").write_text(error, encoding="utf-8")
    cap = probe(workspace).by_name()["sandbox:chromium"]
    assert not cap.available
    for expected in ("AppArmor", "userns", "docs/workspace-first-run.md"):
        assert expected in cap.detail
    assert "--no-sandbox" not in cap.detail
    assert "chromiumSandbox: false" not in cap.detail
