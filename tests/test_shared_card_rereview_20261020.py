"""续跑时保留尝试次数和并发设置交接记录。"""
import json
from dataclasses import replace

import pytest

from aiforstudy.errors import ContractError
from aiforstudy.pipeline.execution_control import ExecutionControl, ExecutionPolicy


def _bound(path, policy, existing=False):
    control = ExecutionControl(policy)
    control.bind(path, run_id='run', require_existing=existing)
    return control


def test_resume_with_new_parallelism_keeps_attempts_and_writes_handoff(tmp_path):
    path = tmp_path / 'execution.json'
    first = _bound(path, ExecutionPolicy(parallelism=2))
    from aiforstudy.pipeline.execution_control import ExecutionScope
    lease = first.acquire_call(ExecutionScope('run', 'U', 'lesson', ''), fingerprint='f')
    lease.finish('response_received')
    resumed = _bound(path, ExecutionPolicy(parallelism=6), existing=True)
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert len(saved['attempts']) == 1
    assert saved['concurrency_handoffs'][0]['from']['parallelism'] == 2
    assert saved['concurrency_handoffs'][0]['to']['parallelism'] == 6
    assert resumed.policy.parallelism == 6


def test_resume_with_other_policy_change_is_still_refused(tmp_path):
    path = tmp_path / 'execution.json'
    _bound(path, ExecutionPolicy(parallelism=2))
    with pytest.raises(ContractError):
        _bound(path, ExecutionPolicy(parallelism=2, call_timeout_seconds=60.0), existing=True)


def test_cli_parallel_default_follows_profile_and_resume_accepts_parallel(tmp_path, monkeypatch):
    from aiforstudy import cli
    args = cli.build_parser().parse_args(['run', '--book', 'b', '--all', '--profile', 'release'])
    assert args.parallel is None
    monkeypatch.setattr('aiforstudy.pipeline.execution_control.load_policy',
                        lambda ws, profile, goal='deliver': ExecutionPolicy(parallelism=18 if profile == 'release' else 1))
    assert cli._resolve_parallel(args, None) == 18
    resume = cli.build_parser().parse_args(['resume', '--run', 'r', '--parallel', '4'])
    assert resume.parallel == 4
