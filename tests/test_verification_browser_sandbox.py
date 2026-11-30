"""The retained media acceptance CLI must not disable Chromium's sandbox."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


def test_media_acceptance_launch_keeps_sandbox_and_reports_launch_failure(tmp_path):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is required to execute the browser acceptance entry')
    # Stop at the external browser boundary: never launch the old unsafe argv.
    # Executing the real entry records its actual Playwright launch options.
    provider = tmp_path / 'playwright-offline.cjs'
    provider.write_text("""const fs = require('node:fs');
exports.chromium = {launch: async options => {
  fs.writeFileSync(process.argv[5] + '/launch-options.json', JSON.stringify(options));
  throw new Error('offline browser launch refused');
}};
""", encoding='utf-8')
    entry = Path(__file__).resolve().parents[1] / 'tools/verify_author_media_fresh_e2e.cjs'
    result = subprocess.run([node, str(entry), str(provider), '/explicit/chromium',
        'http://127.0.0.1:1/index.html', str(tmp_path), '["I","A"]'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    assert 'offline browser launch refused' in result.stderr
    assert result.stdout == '', 'a launch failure cannot fabricate a successful browser report'
    options = json.loads((tmp_path / 'launch-options.json').read_text())
    assert options['executablePath'] == '/explicit/chromium'
    assert options.get('chromiumSandbox') is True
    assert '--no-sandbox' not in options.get('args', [])
    assert '--disable-setuid-sandbox' not in options.get('args', [])
