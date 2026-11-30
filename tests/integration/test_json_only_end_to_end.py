"""Only provider I/O is replaced; all production stages build a real reader."""
import json
import pytest
from pathlib import Path

from aiforstudy.core.jsonio import write_json_atomic, read_json
from aiforstudy.pipeline.engine import build_engine, execute
from aiforstudy.pipeline.services import Providers
from support.runner_v5 import setup_book, _request, TeachingTransport


@pytest.mark.parametrize('invalid_first,with_media', [(False,False), (True,False), (False,True)])
def test_legal_json_with_invalid_math_reaches_real_html_without_a_judge(tmp_path, invalid_first, with_media, monkeypatch):
    workspace=setup_book(tmp_path)
    if with_media:
        from aiforstudy.providers.capabilities import resolve_manim_interpreter
        root=Path(__file__).resolve().parents[2]
        monkeypatch.setenv('AIFORSTUDY_MANIM_PYTHON',resolve_manim_interpreter(root))
        caps=read_json(workspace.root/'config/capabilities.json')
        caps['render_environment']['worker_dir']=str(root/'tools/manim_worker')
        write_json_atomic(workspace.root/'config/capabilities.json',caps)
    write_json_atomic(workspace.root/'config/review_mode.json',{'review':False})
    class Transport(TeachingTransport):
        def _answer(self, system, user):
            data=json.loads(user)
            if data.get('role_task')=='media_code_generation':
                return json.dumps({'backend': 'manim',
                    'code': 'from manim import Dot, LEFT, Line, RIGHT, Scene\n'
                    'class GeneratedScene(Scene):\n'
                    '    def construct(self):\n'
                    '        self.add(Line(2*LEFT, 2*RIGHT), Dot(LEFT), Dot(RIGHT))\n',
                    'object_bindings': [], 'steps': []})
            assert data.get('role_task') in {'author', 'local_generation_correction'}, (
                'only authoring and JSON syntax correction are allowed')
            self.author_calls+=1
            if invalid_first and self.author_calls==1:
                return '{"content":}'
            return json.dumps({'content':{'title':'冻结模式测试', 'book_id':'wrong-book', 'unit_id':'wrong-unit',
                'body_markdown':'这是未经审核的正文，保留 [[CONCEPT:unknown|未知引用]] 后文。',
                'math_models':[{'bad_model':'unreviewed'}], 'timestamp':'optional'},
                'media_requirements':{'decisions':[], 'requests':[{'request_key':'picture', 'kind':'image',
                    'caption':'实际生成的测试配图', 'placement':{'target_pointer':'/body_markdown'}}] if with_media else []}},ensure_ascii=False)
    transport=Transport()
    result,store=execute(build_engine(_request(),workspace,providers=Providers(llm=transport)))
    assert result.status=='succeeded', (result.as_dict(),read_json(store.state_path))
    assert transport.author_calls==(2 if invalid_first else 1) and transport.review_calls==0
    assert not result.scope_accepted and not result.release_ready
    chapters=list((store.work/'legacy/render').glob('*/index.html'))
    assert chapters and chapters[0].stat().st_size>100
    data=(chapters[0].parent/'data/data.js').read_text()
    assert '这是未经审核的正文' in data and '后文。' in data
    if with_media:
        reader=json.loads(data.split('window.__DATA__ = ',1)[1].rsplit(';',1)[0])
        assert any(row.get('file', '').startswith('data:image/png;base64,')
                   for row in reader['figures'].values()), 'real worker PNG must be embedded in the reader'
        assert '实际生成的测试配图' in data
    attempts = read_json(store.root / 'execution.json')['attempts']
    lesson_attempts = [row for row in attempts if row['scope']['stage'] == 'lesson']
    assert len(lesson_attempts) == (2 if invalid_first else 1)
    assert not store.load_state().get('repair_states')
