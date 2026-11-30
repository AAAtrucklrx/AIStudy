"""Actual Runner and repair coordinator; only external media/model work is substituted."""
import json
from pathlib import Path

import pytest

from aiforstudy.core.jsonio import read_json, write_json_atomic
from aiforstudy.core.digest import digest_file
from aiforstudy.core.review_mode import current_review_mode, review_mode


def test_default_balanced_runner_writes_current_media_and_reader(tmp_path, monkeypatch):
    from PIL import Image
    from aiforstudy.blocks.media import code_runtime, validation
    from aiforstudy.checks import offline
    from aiforstudy.pipeline.engine import build_engine, execute
    from aiforstudy.pipeline.services import Providers
    from integration.test_balanced_end_to_end import BalancedTransport
    from support.runner_v5 import setup_book, _request, UNIT
    workspace = setup_book(tmp_path)
    configured = read_json(Path(__file__).resolve().parents[1]/'config/review_mode.json')
    assert configured['mode'] == 'balanced'
    write_json_atomic(workspace.root/'config/review_mode.json', configured)
    calls = {'render':0, 'capture':0, 'modes':[]}
    monkeypatch.setattr(code_runtime, 'preflight_generated_code', lambda *a, **k: {'ok':True})
    from aiforstudy.pipeline import media
    monkeypatch.setattr(media,'_animation_runtime_identity',lambda *a: {'environment':'offline-environment'})
    def render(program, *, context, out_dir, profile, **kwargs):
        calls['render'] += 1
        calls['modes'].append(current_review_mode())
        assert set(context) == {'schema_version','review_mode','request','approved_content','approved_models'}
        path = Path(out_dir)/'figure.png'; path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB',(640,360),'white').save(path)
        return {'status':'ok','source_dir':str(path.parent),'resources':[
            {'kind':'image','relative_path':path.name,'sha256':digest_file(path)}], 'steps':[],
            'compiler_hash':'offline-renderer','environment_hash':'offline-environment','technical_report':{}}
    def capture(path, *, profiles, out_dir, **kwargs):
        calls['capture'] += 1
        target = Path(out_dir)/'display.png'; target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(Path(path).read_bytes())
        return [{'image_path':str(target),'image_hash':digest_file(target),'profile_id':'desktop'}]
    monkeypatch.setattr(code_runtime,'render_generated_code',render)
    monkeypatch.setattr(validation,'capture_display',capture)
    monkeypatch.setattr(offline,'check_browser_execution',lambda *a, **k:
        offline.OfflineCheck('browser-execution','blocked','本测试替代浏览器边界，不作页面质量验收。'))
    transport = BalancedTransport(False)
    result, store = execute(build_engine(_request(),workspace,providers=Providers(llm=transport)))
    assert not result.failed_nodes and not result.blocked_nodes, result.as_dict()
    assert calls == {'render':1,'capture':1,'modes':['balanced']}
    assert transport.roles.count('media_code_generation') == 1
    assert transport.roles.count('media_substantive_review') == 1
    media = read_json(store.work/'products/figures'/f'{UNIT}.json')['payload']
    row = media['requests'][0]
    assert row['state'] == 'fulfilled' and row['review_outcome']['status'] == 'verified'
    assert row['validation']['review_identity'] and len(row['code_attempts']) == 1
    persisted = read_json(store.work/'media'/UNIT/row['request_id']/'result.json')
    assert persisted['validation'] == row['validation']
    interaction = read_json(store.work/'products/interaction'/f'{UNIT}.json')['payload']
    assert interaction['models'] == interaction['mounts'] == []
    chapter = next((store.work/'legacy/render').glob('*/index.html')).parent
    reader = json.loads((chapter/'data/data.js').read_text().split('window.__DATA__ = ',1)[1].rsplit(';',1)[0])
    assert transport.body(0) in json.dumps(reader,ensure_ascii=False)
    assert reader['figures']
    assert read_json(chapter/'browser-report.json')['status'] == 'blocked'
    assert result.preview_available and not result.release_ready
    assert result.review_status != 'passed'


@pytest.mark.parametrize('mode',['balanced','json_only','full'])
def test_interaction_failure_reaches_existing_coordinator_and_repair_prompt(tmp_path, monkeypatch, mode):
    from test_balanced_interaction_integrity import interaction_run
    from aiforstudy.pipeline.repair import RepairCoordinator, RepairBatch, RepairRouteV1, UnitRepairState
    from aiforstudy.pipeline.execution_control import ExecutionPolicy
    stages, ctx, run, content, client = interaction_run(tmp_path,monkeypatch,'empty')
    with review_mode(mode):
        failed = stages.interaction_stage(ctx)
        coordinator = RepairCoordinator(ExecutionPolicy())
        state = UnitRepairState('U')
        batch = coordinator.plan(list(failed.repair_requests),state)
        assert isinstance(batch,RepairBatch)
        assert batch.jobs and batch.jobs[0].owner == 'interaction'
        assert all(RepairRouteV1.from_dict(route).target_stage == 'interaction' for route in failed.repair_routes)
        assert batch.consumes_content_round
        seen = []
        previous_chat = client.chat_json
        def inspect(messages, **kwargs):
            seen.append(messages)
            return previous_chat(messages, **kwargs)
        client.chat_json = inspect
        ctx.repair_batch = batch
        again = stages.interaction_stage(ctx)
    assert seen, again
    assert any('INTERACTION' in str(message) and 'repair' in str(message) for message in seen)
    assert again.repair_requests, 'still-empty output remains a concrete repair issue'
    assert state.content_rounds_by_artifact == {}, 'coordinator plan does not secretly mutate budget'
