"""The production CDP browser accepts workspace runtimes and keeps its sandbox."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest

from aiforstudy.checks import offline

ROOT = Path(__file__).resolve().parents[1]


def executable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)
    return path


@pytest.mark.parametrize('entry', ['delivery', 'playback'])
def test_cdp_node_override_is_workspace_relative_and_precedes_path(tmp_path, monkeypatch, entry):
    selected, old = tmp_path / 'selected', tmp_path / 'old'
    selected.mkdir(); old.mkdir()
    tree = selected / 'candidate'; tree.mkdir()
    (tree / 'index.html').write_text('<!doctype html><title>Offline fixture</title><p>Textbook</p>')
    browser = executable(selected / 'tools/chrome', 'exit 93\n')
    result = {'ok': True, 'evidence': {'selected_node': 'workspace', 'animation': {
        'present': True, 'unit': 'u', 'play': {}, 'captions': {}}}}
    executable(selected / 'tools/node', 'printf \'%s\\n\' ' + shlex.quote(json.dumps(result)) + '\n')
    wrong = executable(old / 'tools/node', 'exit 73\n')
    monkeypatch.chdir(old)
    monkeypatch.setenv('AIFS_BROWSER_NODE', 'tools/node')
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE', str(browser))
    if entry == 'delivery':
        report = offline.run_offline_acceptance(tree_root=tree, node=str(wrong), workspace_root=selected)
        check = next(c for c in report.checks if c.name == 'browser-execution')
    else:
        check = offline.check_animation_playback(tree, node=str(wrong), workspace_root=selected)
    assert check.ok, check.as_dict()
    assert check.evidence['selected_node'] == 'workspace'


def test_missing_explicit_cdp_node_blocks_instead_of_using_fallback(tmp_path, monkeypatch):
    tree = tmp_path / 'candidate'; tree.mkdir()
    (tree / 'index.html').write_text('<p>Textbook</p>')
    browser = executable(tmp_path / 'chrome', 'exit 93\n')
    fallback = executable(tmp_path / 'node', 'printf \'{"ok":true}\'\n')
    monkeypatch.setenv('AIFS_BROWSER_NODE', 'missing-node')
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE', str(browser))
    report = offline.check_browser_execution(tree, node=str(fallback), workspace_root=tmp_path)
    assert report.status == 'blocked'


def test_cdp_launch_keeps_sandbox_and_reports_unavailable_sandbox_as_blocked(tmp_path):
    node = os.environ.get('AIFS_BROWSER_NODE') or shutil.which('node')
    if not node:
        pytest.skip('Node is required to execute the production CDP startup')
    args = tmp_path / 'chrome.args'
    browser = executable(tmp_path / 'chrome', 'printf \'%s\\n\' "$@" > ' + shlex.quote(str(args)) +
                         '\nprintf \'No usable sandbox!\\n\' >&2\nexit 1\n')
    tree = tmp_path / 'candidate'; tree.mkdir()
    result = subprocess.run([node, str(ROOT / 'src/aiforstudy/checks/browser_acceptance.cjs'),
                             str(browser), str(tree)], capture_output=True, text=True, timeout=15)
    assert '--no-sandbox' not in args.read_text().splitlines()
    payload = json.loads(result.stdout)
    assert payload['blocked'] and 'sandbox' in payload['error'].lower()
    assert result.returncode != 0


def test_production_cdp_executes_offline_html_with_real_chromium_sandbox(tmp_path, monkeypatch):
    node, chrome = os.environ.get('AIFS_BROWSER_NODE'), os.environ.get('AIFS_BROWSER_EXECUTABLE')
    if not node or not chrome:
        pytest.skip('Explicit Node and Chromium are required for real sandbox verification')
    assert Path(node).is_file() and Path(chrome).is_file()
    tree = tmp_path / 'candidate'; tree.mkdir()
    (tree / 'index.html').write_text('<!doctype html><meta charset="utf-8"><title>Sandbox textbook</title><main><p>Offline textbook body.</p></main>')
    args = tmp_path / 'chrome.args'
    wrapper = executable(tmp_path / 'tools/chrome', 'printf \'%s\\n\' "$@" > ' + shlex.quote(str(args)) +
                         '\nexec ' + shlex.quote(chrome) + ' "$@"\n')
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE', 'tools/chrome')
    report = offline.check_browser_execution(tree, node=None, workspace_root=tmp_path)
    assert report.ok, report.as_dict()
    assert '--no-sandbox' not in args.read_text().splitlines()
    assert report.evidence['pages'][0]['title'] == 'Sandbox textbook'
    assert not report.evidence['external_requests']
    assert not report.evidence['runtime_errors']


@pytest.mark.parametrize('consumer', ['display', 'render_audit'])
def test_playwright_consumer_requests_sandbox_and_missing_sandbox_is_capability_error(tmp_path, monkeypatch, consumer):
    from aiforstudy.blocks.media.validation import capture_display
    from aiforstudy.errors import CapabilityError
    node = os.environ.get('AIFS_BROWSER_NODE') or shutil.which('node')
    if not node:
        pytest.skip('Node is required to execute the production display startup')
    options = tmp_path / 'launch.json'
    module = tmp_path / 'playwright.cjs'
    module.write_text('exports.chromium={launch:async options=>{require("fs").writeFileSync(' +
                      json.dumps(str(options)) + ',JSON.stringify(options));throw new Error("No usable sandbox");}};')
    browser = executable(tmp_path / 'chrome', 'exit 93\n')
    monkeypatch.setenv('AIFS_BROWSER_NODE', node)
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE', str(browser))
    monkeypatch.setenv('AIFS_PLAYWRIGHT_MODULE', str(module))
    svg = tmp_path / 'figure.svg'
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="navy"/></svg>')
    with pytest.raises(CapabilityError, match='No usable sandbox'):
        if consumer == 'display':
            capture_display(svg, profiles=[], out_dir=tmp_path / 'probe', workspace_root=tmp_path)
        else:
            from aiforstudy.checks.render_audit import audit_delivery
            (tmp_path / 'data').mkdir()
            (tmp_path / 'data/data.js').write_text('window.__DATA__={};')
            (tmp_path / 'index.html').write_text('<p>Textbook</p>')
            audit_delivery(tmp_path, out_dir=tmp_path / 'probe', workspace_root=tmp_path)
    launch = json.loads(options.read_text())
    assert launch.get('chromiumSandbox') is True
    assert '--no-sandbox' not in launch.get('args', [])


def test_production_media_probe_captures_real_sandboxed_chromium(tmp_path, monkeypatch):
    from aiforstudy.blocks.media.validation import capture_display
    node, chrome, module = (os.environ.get(name) for name in (
        'AIFS_BROWSER_NODE', 'AIFS_BROWSER_EXECUTABLE', 'AIFS_PLAYWRIGHT_MODULE'))
    if not all((node, chrome, module)):
        pytest.skip('Explicit Node, Chromium and Playwright are required for real display verification')
    args = tmp_path / 'chrome.args'
    wrapper = executable(tmp_path / 'tools/chrome', 'printf \'%s\\n\' "$@" > ' + shlex.quote(str(args)) +
                         '\nexec ' + shlex.quote(chrome) + ' "$@"\n')
    monkeypatch.setenv('AIFS_BROWSER_EXECUTABLE', str(wrapper))
    svg = tmp_path / 'figure.svg'
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 280 100"><rect width="280" height="100" fill="navy"/></svg>')
    rows = capture_display(svg, profiles=[{'profile_id': 'offline', 'width': 320, 'height': 200,
                                           'content_width': 280}],
                           out_dir=tmp_path / 'probe', workspace_root=tmp_path)
    assert len(rows) == 1 and rows[0]['viewport_width'] == 320
    assert Path(rows[0]['image_path']).read_bytes().startswith(b'\x89PNG')
    assert rows[0]['image_hash'].startswith('sha256:')
    assert '--no-sandbox' not in args.read_text().splitlines()
