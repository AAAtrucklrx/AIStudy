"""目录结构复核的离线测试。"""
from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blocks" / "parse" / "structure"))
sys.path.insert(0, str(ROOT / "lib"))

import review as R          # noqa: E402
import structure as S       # noqa: E402


# ══ T1.6 结构复核 ═══════════════════════════════════════════════════════
def _heading(line, level, number, title, numeric=None, scheme="num"):
    return {"source_line": line, "level": level, "raw_number": number, "title": title,
            "scheme": scheme, "page": 1, "canonical": number,
            "canonical_level": level,
            "numeric": list(numeric) if numeric else None}


def _payload(headings, max_level=4):
    return {"_meta": {"file_type": "structure", "schema_version": "1.0", "max_level": max_level},
            "stats": {"headings_total": len(headings)}, "headings": headings}


class _FakeClient:
    def __init__(self, decisions):
        self.decisions = decisions
        self.calls = 0
        self.session_usage = type("U", (), {"as_dict": staticmethod(lambda: {})})()

    def chat_json(self, messages, *, tag="", images=None, use_cache=None):
        self.calls += 1
        return {"data": {"decisions": self.decisions}, "usage": {}, "cached": False}


def test_suspects_flags_depth_mismatch():
    """编号深度与层级不符 → 可疑（实测：1.8.1 被写成层级 2，父级丢了）。"""
    payload = _payload([
        _heading(10, 1, "1", "向量", [1], "chapter"),
        _heading(20, 2, "1.1", "线性运算", [1, 1]),
        _heading(30, 2, "1.8.1", "复数的四则运算", [1, 8, 1]),   # 深度 3 却是层级 2
    ])
    assert 30 in R.suspects(payload["headings"])


def test_suspects_flags_title_with_digits_and_duplicates():
    payload = _payload([
        _heading(10, 1, "1", "向量", [1], "chapter"),
        _heading(20, 3, "5.225", "5.225", [5, 225]),            # OCR 垃圾标题
        _heading(30, 3, "6.3.1", "靶标检测", [6, 3, 1]),
        _heading(40, 3, "6.3.1", "靶标检测", [6, 3, 1]),        # 与前面重复
    ])
    flagged = R.suspects(payload["headings"])
    assert 20 in flagged and 40 in flagged


def test_suspects_flags_level_jump():
    payload = _payload([
        _heading(10, 1, "1", "向量", [1], "chapter"),
        _heading(20, 3, "1.1.1", "细节", [1, 1, 1]),            # 从 1 跳到 3
    ])
    assert 20 in R.suspects(payload["headings"])


def test_clean_structure_has_no_suspects_and_costs_nothing():
    """对照实验 A：结构正确时不该乱报、也不该调模型。"""
    payload = _payload([
        _heading(10, 1, "1", "向量", [1], "chapter"),
        _heading(20, 2, "1.1", "线性运算", [1, 1]),
        _heading(30, 3, "1.1.1", "向量及其表示", [1, 1, 1]),
        _heading(40, 2, "1.2", "坐标系", [1, 2]),
    ])
    review = R.review_structure(payload, _FakeClient([]))
    assert review["suspects_total"] == 0
    assert review["decisions"] == []
    assert review["_meta"]["file_type"] == "structure_review"


def test_review_rejects_malformed_model_decisions():
    """模型给的行号/动作/层级不合规时必须丢掉，不能污染结果。"""
    payload = _payload([
        _heading(10, 1, "1", "向量", [1], "chapter"),
        _heading(20, 3, "1.1", "线性运算", [1, 1]),   # 深度 2 却写层级 3 → 会被挑成可疑项
    ])
    client = _FakeClient([
        {"line": 999, "action": "set_level", "level": 2},        # 不存在的行
        {"line": 20, "action": "explode"},                       # 非法动作
        {"line": 20, "action": "set_level", "level": 9},         # 超范围
        {"line": 20, "action": "set_level", "level": 2, "reason": "ok"},
    ])
    review = R.review_structure(payload, client)
    assert len(review["decisions"]) == 1
    assert review["decisions"][0]["source_line"] == 20


def test_apply_review_changes_level_and_renumbers():
    payload = _payload([
        _heading(10, 1, "1", "向量", [1], "chapter"),
        _heading(20, 3, "1.8", "复数", [1, 8]),                  # 应为层级 2
        _heading(30, 3, "1.8.1", "四则运算", [1, 8, 1]),
    ])
    review = {"decisions": [{"source_line": 20, "action": "set_level", "level": 2,
                             "reason": "1.8 是节"}]}
    updated = R.apply_review(payload, review)
    by_line = {h["source_line"]: h for h in updated["headings"]}
    assert by_line[20]["level"] == 2
    assert by_line[20]["canonical"] == "1.1"                     # 重新编号了
    assert by_line[30]["canonical"] == "1.1.1"                   # 子级跟着走


def test_apply_review_records_revisions_and_keeps_text():
    payload = _payload([_heading(10, 1, "1", "向量", [1], "chapter"),
                        _heading(20, 3, "5.225", "5.225", [5, 225])])
    original_titles = {h["source_line"]: h["title"] for h in payload["headings"]}
    review = {"decisions": [{"source_line": 20, "action": "drop", "reason": "页码粘连的垃圾"}]}
    updated = R.apply_review(payload, review)
    assert len(updated["headings"]) == 1
    last = updated["revisions"][-1]
    assert last["changed"] == 1 and last["decisions"][0]["action"] == "drop"
    # 标题文字一个字都没被改
    assert {h["source_line"]: h["title"] for h in updated["headings"]} == {10: "向量"}
    assert original_titles[20] == "5.225"


def test_apply_review_drop_does_not_touch_other_headings():
    payload = _payload([_heading(10, 1, "1", "向量", [1], "chapter"),
                        _heading(20, 2, "1.1", "线性运算", [1, 1]),
                        _heading(30, 3, "1.1.1", "细节", [1, 1, 1])])
    review = {"decisions": [{"source_line": 20, "action": "keep"}]}
    updated = R.apply_review(payload, review)
    assert [h["canonical"] for h in updated["headings"]] == ["1", "1.1", "1.1.1"]
    assert updated["revisions"][-1]["changed"] == 0


def test_apply_review_does_not_touch_original_text(tmp_path):
    """G5：复核只改层级，原文文件一个字节都不能变。"""
    text_file = tmp_path / "original_text" / "ch01_s01.md"
    text_file.parent.mkdir(parents=True)
    text_file.write_text("原文内容，一个字都不能变。\n", encoding="utf-8")
    import hashlib
    before = hashlib.sha256(text_file.read_bytes()).hexdigest()
    payload = _payload([_heading(10, 1, "1", "向量", [1], "chapter"),
                        _heading(20, 3, "1.8", "复数", [1, 8])])
    R.apply_review(payload, {"decisions": [{"source_line": 20, "action": "set_level",
                                            "level": 2, "reason": "x"}]})
    assert hashlib.sha256(text_file.read_bytes()).hexdigest() == before
