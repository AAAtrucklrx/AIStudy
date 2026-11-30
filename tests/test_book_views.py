"""Generic historical fixture checks retained for adapter compatibility."""
import json
import sys
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT/"tests") not in sys.path: sys.path.insert(0,str(ROOT/"tests"))
from fixtures import synth_book

def test_synthetic_book_lessons_are_explicitly_unverified_historical_fixtures(tmp_path):
    book = synth_book.build(tmp_path)
    for unit in book.unit_ids:
        lesson = book.lesson(unit)
        assert lesson["checks"]["problems"] == [], f"{unit}: {lesson['checks']['problems']}"
        assert lesson["checks"]["synthetic"] is True
        assert lesson["checks"]["quality_verified"] is False
    # 形状要求：2 章、每章 2 节、每节一个公式 + 一个例题
    assert len(book.chapter_ids) == 2
    for chapter in book.chapter_ids:
        chapter_units = [u for u in book.unit_ids if u.startswith(chapter + "-")]
        assert len(chapter_units) == 2, chapter
        for unit in chapter_units:
            lesson = book.lesson(unit)
            assert [e["kind"] for e in lesson["explainables"]] == ["formula"], unit
            assert len(lesson["examples"]) == 1, unit


def test_stale_concept_copy_on_a_delivery_page_is_caught(tmp_path):
    """改一下概念表里**这页用到的**概念 → 第 11 条不变量必须报这一页过期。

    为什么要有这条（实测的真实缺陷）：交付页嵌着一份概念表副本（抽屉里的名字/解释/
    "出现在哪些节"），而 `built_from` 只钉教案 revision —— 概念表变了它**天然失明**。
    当时 3 个页面分别有 16/14/11 处副本与概念表不一致，**没有任何东西会报错**。
    """
    import json as _json
    import sys as _sys
    from pathlib import Path as _P
    root = _P(__file__).resolve().parents[1]
    _sys.path.insert(0, str(root))
    from blocks.render.build import concept_copy_fingerprint

    page_copy = {"C-1": {"id": "C-1", "name": "向量", "type": "definition",
                         "brief": "b", "explanation": "e", "formal": None,
                         "occurrences": [{"unit_id": "CH01"}]}}
    recorded = concept_copy_fingerprint(page_copy)
    # 未变 → 指纹一致
    assert concept_copy_fingerprint(page_copy)["fingerprint"] == recorded["fingerprint"]
    # 改了名字 → 指纹必须变（页面里嵌的就是名字）
    changed = _json.loads(_json.dumps(page_copy))
    changed["C-1"]["name"] = "向量（改名了）"
    assert concept_copy_fingerprint(changed)["fingerprint"] != recorded["fingerprint"]
    # 改了 occurrences → 也必须变（"这个记号出现在哪些节"就是抽屉里那行）
    changed2 = _json.loads(_json.dumps(page_copy))
    changed2["C-1"]["occurrences"] = [{"unit_id": "CH01"}, {"unit_id": "CH02"}]
    assert concept_copy_fingerprint(changed2)["fingerprint"] != recorded["fingerprint"]
