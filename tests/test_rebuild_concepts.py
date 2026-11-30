"""Current concept preparation planning and ordering, independent of retired doctor."""
import json
from support.runner_v5 import setup_book,_request,UNIT

def test_current_plan_with_missing_concepts_is_read_only_and_admits_preparation(tmp_path,capsys,monkeypatch):
    from aiforstudy.cli import main
    from aiforstudy.providers.gateway import Gateway
    ws=setup_book(tmp_path);(ws.root/'book/parse/concepts.json').unlink()
    before={str(p.relative_to(ws.root)):(p.read_bytes(),p.stat().st_mtime_ns) for p in ws.root.rglob('*') if p.is_file()}
    monkeypatch.setattr(Gateway,'call',lambda *a,**k:(_ for _ in ()).throw(AssertionError('plan cannot regenerate concepts')))
    assert main(['plan','--workspace',str(ws.root),'--book','mini-book','--units',UNIT,'--json'])==0
    result=json.loads(capsys.readouterr().out)
    assert result['requires_preparation'] is True
    assert 'concepts' in [r['stage'] for r in result['preparation']]
    assert before=={str(p.relative_to(ws.root)):(p.read_bytes(),p.stat().st_mtime_ns) for p in ws.root.rglob('*') if p.is_file()}


def test_current_graph_prepares_concepts_before_any_author_node(tmp_path):
    from aiforstudy.pipeline.engine import build_engine
    ws=setup_book(tmp_path);engine=build_engine(_request(),ws)
    order=list(engine.graph.order())
    assert 'concepts' in order
    lessons=[n for n in engine.graph.nodes if n.stage=='lesson']
    assert lessons
    assert all('concepts' in n.requires for n in lessons)
    assert all(order.index('concepts')<order.index(n.node_id) for n in lessons)
