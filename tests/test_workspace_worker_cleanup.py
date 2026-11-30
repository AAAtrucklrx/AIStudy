"""A timed-out native speech job cannot outlive the shared GPU lease."""
import os
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from aiforstudy.blocks.media.local_narration import run_worker


def running(pid):
    state = subprocess.run(['ps', '-p', str(pid), '-o', 'stat='],
                           capture_output=True, text=True, check=False).stdout.strip()
    return bool(state and not state.startswith('Z'))


@pytest.mark.parametrize('has_cancel_token', [False, True])
def test_timed_out_speech_worker_stops_descendants_before_return(tmp_path, has_cancel_token):
    child_pid = tmp_path / 'child.pid'
    script = ('import subprocess,sys,time\nfrom pathlib import Path\n'
              'child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"],'
              'stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n'
              f'Path({str(child_pid)!r}).write_text(str(child.pid))\n'
              'time.sleep(60)\n')
    cancel = SimpleNamespace(cancelled=False) if has_cancel_token else None
    pid = None
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            run_worker([sys.executable, '-c', script], timeout=1, env=None, cancel=cancel)
        assert child_pid.is_file(), 'fixture child must launch before timeout'
        pid = int(child_pid.read_text())
        assert not running(pid), 'worker returned while its native child still owned resources'
    finally:
        if pid is None and child_pid.is_file():
            pid = int(child_pid.read_text())
        if pid is not None and running(pid):
            os.kill(pid, signal.SIGKILL)
