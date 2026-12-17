"""One chapter recap and one optional review, both grounded in the same lessons."""
import json
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from ...contracts.review import parse_review_result
from ...core import prompt_assets
from ...core.review_mode import review_enabled, unreviewed
from .generation_corrections import run_local_generation, shape_error


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SymbolEntry(BaseModel):
    symbol: Text
    meaning: Text
    scope: Text


class SummaryItem(BaseModel):
    topic: Text
    when_to_use: Text
    core_intuition: Text
    first_step: Text
    pitfalls: Text


class ChapterSummaryV1(BaseModel):
    chapter_id: Text
    title: Text
    symbol_table: list[SymbolEntry]
    items: list[SummaryItem] = Field(min_length=1)
    cross_section_map: str = ''


def _lesson(lesson):
    """Keep the complete main text and method evidence, excluding original source copies."""
    def project(rows, *fields):
        if not isinstance(rows, list):
            return []
        return [{k: row[k] for k in fields if row.get(k)}
                for row in rows if isinstance(row, dict)]

    plan = lesson.get('teaching_plan')
    return {
        **{k: lesson.get(k) for k in ('unit_id', 'title', 'body_markdown', 'summary')},
        'claims': project(plan.get('claims') if isinstance(plan, dict) else [],
                          'conditions', 'conclusion', 'symbols'),
        'notation': project(lesson.get('notation'), 'symbol', 'meaning'),
        'concepts': project(lesson.get('concepts'), 'name', 'summary'),
        'annotations': project(lesson.get('annotations'), 'title', 'markdown'),
        'explainables': project(lesson.get('explainables'), 'name', 'what', 'why', 'markdown',
                                'key_points', 'pitfalls'),
        'examples': project(lesson.get('examples'), 'statement', 'approach', 'basis',
                            'conclusion', 'key_points', 'pitfalls'),
    }


def _request(chapter_id, lessons, client, journal, input_hash, validate, **candidate):
    task = 'chapter_summary_review' if candidate else 'chapter_summary'
    payload = {'role_task': task, 'chapter_id': chapter_id, 'input_hash': input_hash,
               'lessons': [_lesson(row) for row in lessons], **candidate}
    messages = [
        {'role': 'system', 'content': prompt_assets.load_prompt_asset('content/chapter_summary.md').text},
        {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False, separators=(',', ':'))},
    ]
    tag = task.replace('_', '-')
    return run_local_generation(messages, client, validate, tag=f'{tag}:{chapter_id}',
        correction_tag=f'{tag}-correction:{chapter_id}', correction_journal=journal, max_corrections=2)


def generate_summary(chapter_id, lessons, client, *, journal, input_hash=''):
    def validate(raw):
        try:
            result = ChapterSummaryV1.model_validate(raw)
        except ValidationError as exc:
            detail = exc.errors(include_input=False, include_url=False)
            raise shape_error(str(detail), code='chapter_summary_shape',
                fix='按指定字段修复对象格式，保留已有教学内容。',
                passing_criterion='返回含章号、标题、带 topic 标题的实战卡条目和符号表的完整对象。') from exc
        if result.chapter_id != chapter_id:
            raise shape_error('小结章号与输入不一致', code='chapter_id', path='/chapter_id',
                              fix='复制输入章号。', passing_criterion=chapter_id)
        return result.model_dump(mode='json')

    return _request(chapter_id, lessons, client, journal, input_hash, validate)


def review_summary(summary, lessons, client, *, journal, input_hash=''):
    if not review_enabled():
        return unreviewed()
    retained = {}
    return _request(summary['chapter_id'], lessons, client, journal, input_hash,
                    lambda raw: parse_review_result(raw, retained=retained),
                    candidate_summary=summary)
