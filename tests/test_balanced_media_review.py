"""Limited media review uses real pixels and preserves unresolved findings."""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from PIL import Image

from aiforstudy.core.review_mode import review_override
from aiforstudy.core.digest import digest_file

ROOT = Path(__file__).parents[1]
CONTENT = {'unit_id': 'U', 'body_markdown': '向量终点应为 (2, 1)。'}
REQUEST = {'request_id': 'R', 'kind': 'drawing', 'caption': '观察向量', 'acceptance_criteria': []}
PROGRAM = {'code': 'from manim import Scene, Arrow, ORIGIN, RIGHT, UP\nclass GeneratedScene(Scene):\n    def construct(self):\n        self.add(Arrow(ORIGIN, 2*RIGHT+UP, buff=0))\n'}


class Reviewer:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def chat_json(self, messages, *, images, **kwargs):
        assert images and all(Path(p).is_file() for p in images)
        self.calls.append((deepcopy(messages), deepcopy(kwargs), list(images)))
        response = self.responses[min(len(self.calls)-1, len(self.responses)-1)]
        if isinstance(response, Exception):
            raise response
        return deepcopy(response) if isinstance(response, str) else {'data': deepcopy(response)}


class Maker:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = responses or [PROGRAM]

    def chat_json(self, messages, **kwargs):
        self.calls.append(deepcopy(messages))
        response = self.responses[min(len(self.calls)-1, len(self.responses)-1)]
        if isinstance(response, Exception):
            raise response
        return response if isinstance(response, str) else {'data': deepcopy(response)}


def verdict(status):
    issues = [{'message': '箭头终点画成 (1,2)，与正文 (2,1) 不符。'}] if status == 'fail' else []
    warnings = [{'message': '建议补一条可选图注。'}] if status == 'warn' else []
    return {'blocking_issues': issues, 'warnings': warnings}


@pytest.fixture(autouse=True)
def offline_display(monkeypatch):
    # Use real image files while replacing the external browser capture.
    from aiforstudy.blocks.media import validation
    monkeypatch.setattr(validation, 'capture_display', lambda path, **kwargs: [
        {'image_path': str(path), 'image_hash': digest_file(path)}])


def offline_renderer(monkeypatch, *, kind='image'):
    from aiforstudy.blocks.media import code_runtime
    monkeypatch.setattr(code_runtime, 'preflight_generated_code', lambda *args, **kwargs: {'ok': True})

    def render(program, *, out_dir, **kwargs):
        out_dir.mkdir(parents=True, exist_ok=True)
        row = picture(out_dir)
        row['resources'][0]['kind'] = kind
        return {**row, 'status': 'rendered', 'steps': [], 'technical_report': {},
                'compiler_hash': 'offline', 'environment_hash': 'offline'}

    monkeypatch.setattr(code_runtime, 'render_generated_code', render)


def picture(tmp_path):
    path = tmp_path/'actual.png'
    Image.new('RGB', (300, 200), 'navy').save(path)
    return {'source_dir': str(tmp_path), 'resources': [{'kind': 'image', 'relative_path': path.name,
                                                      'sha256': digest_file(path)}]}


@pytest.mark.parametrize('kind', ['drawing', 'animation'])
def test_four_dimensions_match_in_production_and_review(tmp_path, monkeypatch, kind):
    from aiforstudy.blocks.media import validation
    from aiforstudy.blocks.media.code_generation import media_code_prompt
    from aiforstudy.blocks.media.review_policy import build_media_review_prompt
    request = {**REQUEST, 'kind': kind}
    row = picture(tmp_path)
    monkeypatch.setattr(validation, '_substantive_targets',
                        lambda *args: ([(row['resources'][0], tmp_path/'actual.png')], []))
    reviewer = Reviewer([verdict('pass')])
    with review_override(True):
        messages = media_code_prompt(request, content=CONTENT, approval={})
        validation.validate_media(request, row, client=reviewer, content=CONTENT, workspace_root=ROOT)
    contract = json.loads(messages[-1]['content'])['quality_contract']
    rules = '\n'.join(item['statement'] for item in contract['criteria'])
    prompts = (messages[0]['content'], reviewer.calls[0][0][0]['content'],
               build_media_review_prompt(kind).text, rules)
    for text in prompts:
        for term in ('箭头', '顺逆时针', '右手定则', '顶点', '区域', '步号', '一一对应',
                     '连接关系', '漏边', '误导边', '变化过程', '步前→步后', 'fail'):
            assert term in text
        if kind == 'animation':
            for term in ('关键帧', '字幕', 'expected_change', '未抽帧', '极小具体实例', '一般符号'):
                assert term in text
    if kind == 'drawing':
        assert '字幕' not in build_media_review_prompt(kind).text


def test_balanced_reviews_real_picture_with_content_without_metadata_gates(tmp_path):
    from aiforstudy.blocks.media.validation import validate_media
    reviewer = Reviewer([verdict('fail')])
    with review_override(True):
        report = validate_media(REQUEST, picture(tmp_path), client=reviewer, content=CONTENT, workspace_root=ROOT)
    assert report['ok'] is False
    assert report['review_outcome']['issues'] == verdict('fail')['blocking_issues']
    assert report['review_outcome']['status'] == 'fail'
    assert len(reviewer.calls) == 1
    assert CONTENT['body_markdown'] in reviewer.calls[0][0][-1]['content']


@pytest.mark.parametrize('statuses,count,outcome', [(['pass'], 1, 'pass'), (['warn'], 1, 'warn'),
                                                  (['fail', 'pass'], 2, 'pass'), (['fail'], 3, 'fail')])
def test_balanced_code_revision_is_bounded_and_persisted(tmp_path, monkeypatch, statuses, count, outcome):
    from aiforstudy.blocks.media.code_execution import execute_code
    offline_renderer(monkeypatch)
    maker, reviewer = Maker(), Reviewer([verdict(s) for s in statuses])
    kwargs = dict(content=CONTENT, approval={}, out_dir=tmp_path, client=maker,
                  reviewer=reviewer, workspace_root=ROOT)
    with review_override(True):
        row = execute_code(REQUEST, **kwargs)
        resumed = execute_code(REQUEST, previous=row, **kwargs)
    assert row['review_outcome']['status'] == outcome, row
    assert row['state'] == ('fulfilled' if outcome in ('pass', 'warn') else 'failed')
    assert row['review_outcome']['rounds'] == count - 1
    assert row['review_outcome']['warnings'] == verdict(outcome)['warnings']
    assert len(maker.calls) == count and len(reviewer.calls) == count
    assert len(row['code_attempts']) == count == len(resumed['code_attempts'])
    assert all((Path(row['source_dir'])/r['relative_path']).is_file() for r in row['resources'])
    if count > 1:
        assert '箭头终点画成' in maker.calls[1][-1]['content']
    saved = json.loads((tmp_path/'result.json').read_text())
    assert saved['review_outcome'] == row['review_outcome'] == resumed['review_outcome']


def test_balanced_review_syntax_uses_five_corrections_then_keeps_skipped(tmp_path):
    from aiforstudy.blocks.media.validation import validate_media
    reviewer = Reviewer(['{"verdicts": ['])
    row = picture(tmp_path)
    with review_override(True):
        report = validate_media(REQUEST, row, client=reviewer, content=CONTENT, workspace_root=ROOT)
        replayed = validate_media(REQUEST, row, client=reviewer, content=CONTENT, workspace_root=ROOT)
    assert report['review_outcome']['status'] == 'skipped'
    assert len(reviewer.calls) == 6
    assert replayed['review_outcome']['status'] == 'skipped'
    assert '原' in reviewer.calls[1][0][-1]['content']
    assert list(tmp_path.rglob('*corrections*.json'))


def test_balanced_animation_reviews_decoded_final_video_without_step_declarations(tmp_path):
    from aiforstudy.blocks.media.code_runtime import render_generated_code
    from aiforstudy.blocks.media.validation import validate_media
    request = {**REQUEST, 'kind': 'animation'}
    code = 'from manim import *\nclass GeneratedScene(Scene):\n    def construct(self):\n        d=Dot()\n        self.add(d)\n        self.play(d.animate.shift(RIGHT),run_time=.4)\n'
    reviewer = Reviewer([verdict('pass')])
    with review_override(True):
        row = render_generated_code({'code': code}, context={'request': request}, out_dir=tmp_path,
                                    workspace_root=ROOT, profile='final')
        assert row['status'] == 'rendered', row
        assert row['review_enabled'] == True
        report = validate_media(request, row, client=reviewer, content=CONTENT, workspace_root=ROOT)
    assert report['ok'] is True, report
    frames = [e for e in report['evidence_catalog'].values() if e['kind'] == 'rendered_frame']
    times = {f['source_time_seconds'] for f in frames}
    assert len(times) == 1 and min(times) > .2
    assert all('poster' not in f['source_path'] for f in frames)
    assert len(reviewer.calls) == 1
    assert report['technical_checks'][0]['evidence']['sample_times_seconds']
    assert '无可用分步时点' in report['technical_checks'][0]['detail']
    assert len(reviewer.calls[0][0][-1]['image_labels']) == 1


@pytest.mark.parametrize('step_location', ['animation', 'root'])
def test_balanced_animation_review_receives_produced_steps_and_actual_caption_text(tmp_path, monkeypatch, step_location):
    from aiforstudy.blocks.media import validation
    row = picture(tmp_path)
    steps = [{'step_id': 'S1', 'start': 0, 'end': 2, 'caption': '制作分镜中的字幕',
              'observation': '观察终点', 'expected_change': '由左向右移动'}]
    if step_location == 'animation':
        row['animation'] = {'steps': deepcopy(steps)}
    else:
        row['steps'] = deepcopy(steps)
    texts = {'captions': 'WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n实际字幕：点由右向左移动。\n',
             'transcript': 'S1  00:00:00.000 — 00:00:02.000\n实际讲稿与分镜不同，须由审核判断。\n'}
    for kind, text in texts.items():
        path = tmp_path / ('captions.vtt' if kind == 'captions' else 'transcript.txt')
        path.write_text(text, encoding='utf-8')
        row['resources'].append({'kind': kind, 'relative_path': path.name, 'sha256': digest_file(path)})
    original = deepcopy(row)
    monkeypatch.setattr(validation, '_substantive_targets',
                        lambda *args: ([(row['resources'][0], tmp_path/'actual.png')], []))
    reviewer = Reviewer([verdict('warn')])
    with review_override(True):
        report = validation.validate_media({**REQUEST, 'kind': 'animation'}, row,
            client=reviewer, content=CONTENT, workspace_root=ROOT)
    assert len(reviewer.calls) == 1
    payload = json.loads(reviewer.calls[0][0][-1]['content'])
    assert payload['animation']['steps'] == steps
    captions = [e for e in payload['evidence_catalog'].values() if e['kind'] == 'captions']
    assert {e['caption_form']: e['text'] for e in captions} == texts
    assert all(e['sha256'] == digest_file(Path(e['path'])) for e in captions)
    assert report['review_outcome']['status'] == 'warn'
    assert row == original


def test_balanced_animation_missing_optional_steps_and_text_still_reaches_reviewer(tmp_path, monkeypatch):
    from aiforstudy.blocks.media import validation
    row = picture(tmp_path)
    monkeypatch.setattr(validation, '_substantive_targets',
                        lambda *args: ([(row['resources'][0], tmp_path/'actual.png')], []))
    reviewer = Reviewer([verdict('warn')])
    with review_override(True):
        report = validation.validate_media({**REQUEST, 'kind': 'animation'}, row,
            client=reviewer, content=CONTENT, workspace_root=ROOT)
    assert len(reviewer.calls) == 1
    payload = json.loads(reviewer.calls[0][0][-1]['content'])
    assert 'animation' not in payload
    assert not any(e['kind'] == 'captions' for e in payload['evidence_catalog'].values())
    assert report['review_outcome']['status'] == 'warn'
    assert report['review_failure'] == {}


@pytest.mark.parametrize('response', [RuntimeError('review provider unavailable'),
    {'blocking_issues': [{'target_artifact_kind': 'content', 'message': '正文数值自相矛盾。'}], 'warnings': []}])
def test_transport_or_content_problem_does_not_rebuy_code(tmp_path, monkeypatch, response):
    from aiforstudy.blocks.media.code_execution import execute_code
    offline_renderer(monkeypatch)
    maker, reviewer = Maker(), Reviewer([response])
    with review_override(True):
        row = execute_code(REQUEST, content=CONTENT, approval={}, out_dir=tmp_path,
                           client=maker, reviewer=reviewer, workspace_root=ROOT)
    assert row['resources'] and row['state'] == ('needs_review' if isinstance(response, Exception) else 'failed')
    assert len(maker.calls) == 1 and len(reviewer.calls) == 1
    if isinstance(response, Exception):
        assert 'review provider unavailable' in row['reason']
    else:
        assert row['review_outcome']['issues'] == response['blocking_issues']


@pytest.mark.parametrize('exhausted', [False, True])
def test_code_json_corrections_do_not_multiply_candidate_attempts(tmp_path, monkeypatch, exhausted):
    from aiforstudy.blocks.media.code_execution import execute_code
    offline_renderer(monkeypatch)
    maker = Maker(['{"code":', '{"code":', '{"code":' if exhausted else PROGRAM])
    reviewer = Reviewer([verdict('pass')])
    with review_override(True):
        row = execute_code(REQUEST, content=CONTENT, approval={}, out_dir=tmp_path,
                           client=maker, reviewer=reviewer, workspace_root=ROOT)
        if exhausted:
            resumed = execute_code(REQUEST, content=CONTENT, approval={}, out_dir=tmp_path,
                                   client=maker, reviewer=reviewer, workspace_root=ROOT, previous=row)
            assert len(resumed['code_attempts']) == 1
    assert len(maker.calls) == (6 if exhausted else 3) and len(row['code_attempts']) == 1, row
    assert len(reviewer.calls) == (0 if exhausted else 1)
    assert row['state'] == ('failed' if exhausted else 'fulfilled')


def test_failed_later_generation_preserves_last_real_media_and_original_verdict(tmp_path, monkeypatch):
    from aiforstudy.blocks.media.code_execution import execute_code
    offline_renderer(monkeypatch)
    maker, reviewer = Maker([PROGRAM, RuntimeError('generation provider unavailable')]), Reviewer([verdict('fail')])
    with review_override(True):
        row = execute_code(REQUEST, content=CONTENT, approval={}, out_dir=tmp_path,
                           client=maker, reviewer=reviewer, workspace_root=ROOT)
    assert len(maker.calls) == 2 and len(reviewer.calls) == 1
    assert row['resources'] and row['state'] == 'failed'
    assert row['review_outcome']['status'] == 'fail'
    assert row['review_outcome']['rounds'] == 1
    assert row['review_outcome']['issues'][0] == verdict('fail')['blocking_issues'][0]
    assert 'generation provider unavailable' in row['reason']


def test_valid_json_nonprogram_is_feedback_for_execution_not_a_metadata_gate(tmp_path, monkeypatch):
    from aiforstudy.blocks.media.code_execution import execute_code
    offline_renderer(monkeypatch)
    maker, reviewer = Maker([42, PROGRAM]), Reviewer([verdict('pass')])
    with review_override(True):
        row = execute_code(REQUEST, content=CONTENT, approval={}, out_dir=tmp_path,
                           client=maker, reviewer=reviewer, workspace_root=ROOT)
    assert row['state'] == 'fulfilled', row
    assert len(maker.calls) == 2
    assert '42' in maker.calls[1][-1]['content']


def test_compiled_profile_binds_generation_and_review_without_resetting_budget(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from aiforstudy.blocks.content.content_policy import load_learner_profile
    from aiforstudy.blocks.media.code_execution import execute_code
    from aiforstudy.pipeline import content_stages, media_stages
    from support.content_case import teaching_case

    content, source = teaching_case()
    intent = {'requests': [{'kind':'image', 'request_key':'X', 'learner_profile': {'media_redlines':['冒充档案']}}]}
    monkeypatch.setattr(content_stages, '_frozen_context', lambda ctx: source)
    monkeypatch.setattr(media_stages, '_load_author_media', lambda ctx, content: intent)
    ctx = SimpleNamespace(context=SimpleNamespace(book_id=content['book_id']))
    offline_renderer(monkeypatch)
    maker, reviewer = Maker(), Reviewer([verdict('pass')])
    kwargs = dict(content=content, approval={}, out_dir=tmp_path, client=maker, reviewer=reviewer)
    with review_override(True):
        request, = media_stages._compile_requirements(ctx, content, {}, {})['requests']
        assert 'learner_profile' not in request
        first = execute_code(request, **kwargs)
        profile = load_learner_profile('discrete-graph').as_dict()
        source['learner_profile'] = profile
        updated, = media_stages._compile_requirements(ctx, content, {}, {})['requests']
        next_row = execute_code(updated, **kwargs)
        replay = execute_code(updated, **kwargs)
    assert updated['request_id'] == request['request_id']
    assert first['code_generation_identity'] != next_row['code_generation_identity']
    assert first['validation']['review_identity'] != next_row['validation']['review_identity']
    assert len(replay['code_attempts']) == len(maker.calls) == len(reviewer.calls) == 2
    hints = {k: profile[k] for k in ('example_patterns', 'visual_triggers', 'media_redlines')}
    for messages in (maker.calls[-1], reviewer.calls[-1][0]):
        payload = json.loads(messages[-1]['content'])
        assert payload['request']['learner_profile'] == hints
        assert '冒充档案' not in messages[-1]['content']
