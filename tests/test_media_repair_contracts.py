"""Media pointers and source evidence retain strict mathematical boundaries."""
import json
from pathlib import Path
from aiforstudy.blocks.visual.spec import parse_visual_spec


def test_visual_dependency_is_json_pointer_not_filesystem_path():
    spec=json.loads((Path(__file__).parent/'fixtures/visual/vector-sum.spec.json').read_text())
    spec['dependency_paths']=['/teaching_plan/claims/0']
    assert parse_visual_spec(spec).dependency_paths==('/teaching_plan/claims/0',)
