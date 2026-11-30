"""Planning and preparation run without a pre-extracted concept index."""
from dataclasses import replace
import json
import shutil

from aiforstudy.contracts.enums import Goal
from support.runner_v5 import setup_book, _request, UNIT


def without_legacy_concepts(tmp_path):
    workspace = setup_book(tmp_path)
    parse = workspace.root / 'book/parse'
    (parse / 'concepts.json').unlink()
    shutil.rmtree(parse / 'concepts.parts')
    return workspace


def test_plan_is_read_only_and_does_not_require_concepts(tmp_path, capsys):
    from aiforstudy.cli import main

    workspace = without_legacy_concepts(tmp_path)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns)
              for p in workspace.root.rglob('*') if p.is_file()}
    assert main(['plan', '--workspace', str(workspace.root), '--book',
                 'mini-book', '--units', UNIT, '--json']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['resolved_scope'] == [UNIT]
    assert not result['requires_preparation'] and not result['preparation']
    assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns)
                      for p in workspace.root.rglob('*') if p.is_file()}


def test_prepare_stops_at_unit_sources_without_a_model_call(tmp_path):
    from aiforstudy.pipeline.engine import run_request
    from aiforstudy.pipeline.services import Providers

    workspace = without_legacy_concepts(tmp_path)
    request = replace(_request(), goal=Goal.PREPARE)
    calls = []

    def transport(**kwargs):
        calls.append(kwargs)
        raise AssertionError('prepared textbook should not call a model')

    result, store, _ = run_request(request, workspace, providers=Providers(llm=transport))
    assert result.status == 'succeeded', result.as_dict()
    assert tuple(store.node_states()) == ('mineru', 'toc', 'structure', 'export', 'body')
    assert not calls
    assert not (store.work / 'products/concept_registry.json').exists()
