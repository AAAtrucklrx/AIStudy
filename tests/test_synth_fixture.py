"""Generic historical fixture checks retained for adapter compatibility."""
import json
import sys
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT/"tests") not in sys.path: sys.path.insert(0,str(ROOT/"tests"))
from fixtures import synth_book

def test_fixture_builds_a_two_by_two_contract_legal_book(tmp_path):
    book = synth_book.build(tmp_path)
    assert book.chapter_ids == ("CH01", "CH02")
    assert book.unit_ids == ("CH01-S01", "CH01-S02", "CH02-S01", "CH02-S02")
    for chapter in book.chapter_ids:
        assert len([u for u in book.unit_ids if u.startswith(chapter + "-")]) == 2
    for unit in book.unit_ids:
        lesson = book.lesson(unit)
        assert lesson["checks"]["synthetic"] is True and lesson["checks"]["quality_verified"] is False
        assert lesson["checks"]["problems"] == [], f"{unit}: {lesson['checks']['problems']}"
        assert [e["kind"] for e in lesson["explainables"]] == ["formula"], unit
        assert len(lesson["examples"]) == 1, unit
        assert len(lesson["examples"][0]["steps"]) >= 2, unit


def test_fixture_writes_every_file_the_contract_needs(tmp_path):
    """逐个点名（以 doctor.py / make_delivery_package.py 的真实读取路径为准）。"""
    book = synth_book.build(tmp_path)
    parse_files = ("chapters.json", "toc.v2.json", "body.json", "concepts.json",
                   "exercises.json", "images.json", "ingest.json")
    for name in parse_files:
        assert (book.parse / name).is_file(), name
    for name in ("concepts.parts", "concepts.gaps.parts", "original_text", "images"):
        assert (book.parse / name).is_dir(), name
    for unit in book.unit_ids:
        assert (book.parse / "concepts.parts" / f"{unit}.json").is_file(), unit
        assert (book.parse / "original_text" / f"{unit}.md").is_file(), unit
    for name in ("lessons.index.json", "snapshot.json"):
        assert (book.lessons / name).is_file(), name
    assert (book.lessons / "chapter-runs" / "CH01.json").is_file()
    for unit in book.unit_ids:
        assert (book.lessons / "lessons" / f"{unit}.json").is_file(), unit
        assert (book.audit / f"{unit}.loop.json").is_file(), unit
        assert (book.audit / f"{unit}.stuck.jsonl").is_file(), unit
    for name in ("render.index.json", "范围.json", "index.html"):
        assert (book.page / name).is_file(), name
    for name in ("data/data.js", "assets/app.js"):
        assert (book.page / name).is_file(), name
    # 交付页三件套里医生点名要的两个字段
    idx = book.page_index()
    assert idx["counts"]["units"] == len(idx["scope"]) == 4
    assert set(idx["built_from"]) == set(book.unit_ids)
    assert idx["built_from_concepts"]["fingerprint"]
    assert book.scope_plan()["原本要做"] == list(book.unit_ids)


def test_unknown_breakage_name_is_rejected_loudly(tmp_path):
    with pytest.raises(ValueError, match="未知的 broken"):
        synth_book.build(tmp_path, broken="不存在的破坏方式")
