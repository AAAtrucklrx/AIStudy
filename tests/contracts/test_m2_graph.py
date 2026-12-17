"""Execution graph structure and scope contracts."""
from __future__ import annotations

import pytest

from aiforstudy.contracts.enums import Goal, Profile, SelectorKind
from aiforstudy.contracts.request import Selectors
from aiforstudy.contracts.scope import ScopePlan
from aiforstudy.errors import ContractError
from aiforstudy.pipeline.graph import (CANONICAL_STAGES, GRAPH_VERSION, GRAIN_BOOK, GRAIN_CHAPTER,
                                       GRAIN_SCOPE, GRAIN_UNIT, build_graph,
                                       graphs_equivalent_for_scope,
                                       stage)


def make_plan(units, *, goal=Goal.DELIVER, profile=Profile.RELEASE, kind=SelectorKind.ALL):
    return ScopePlan(request_digest="sha256:" + "0" * 64, book_id="b", goal=goal,
                     profile=profile,
                     selectors=Selectors(kind=kind, values=() if kind is SelectorKind.ALL
                                         else tuple(units)),
                     resolved_scope=tuple(units), requires_preparation=False,
                     chapter_order=("CH01", "CH02"),
                     chapter_units=tuple((chapter, tuple(u for u in units if u.startswith(chapter)))
                                         for chapter in ("CH01", "CH02")
                                         if any(u.startswith(chapter) for u in units)))


UNITS = ("CH01-S01", "CH01-S02", "CH02-S01", "CH02-S02")


# ────────────────────────────────────────── 同图

@pytest.mark.parametrize("scope", [
    ("CH01-S01",),
    ("CH01-S01", "CH02-S01"),
    UNITS,
])
def test_stage_order_is_the_same_for_every_scope(scope):
    one = build_graph(make_plan(("CH01-S01",), kind=SelectorKind.CHAPTERS))
    other = build_graph(make_plan(scope, kind=SelectorKind.CHAPTERS))
    assert graphs_equivalent_for_scope(one, other), (
        "单章/多章/整本的**阶段顺序**必须一致（R02：只改变 scope）")


def test_scope_only_changes_the_number_of_instances():
    small = build_graph(make_plan(("CH01-S01",), kind=SelectorKind.CHAPTERS))
    big = build_graph(make_plan(UNITS))
    small_stages = {n.stage for n in small.nodes}
    big_stages = {n.stage for n in big.nodes}
    assert small_stages <= big_stages
    assert len(big.nodes) > len(small.nodes)
    # 书级阶段各自只有一份，不随作用域翻倍
    for spec in CANONICAL_STAGES:
        if spec.grain == GRAIN_BOOK:
            assert sum(1 for n in big.nodes if n.stage == spec.name) == 1


def test_graph_is_deterministic():
    a = build_graph(make_plan(UNITS))
    b = build_graph(make_plan(UNITS))
    assert a.order() == b.order()
    assert a.digest() == b.digest()


# ────────────────────────────────────────── 依赖闭合（错了不报错的那一类）

def test_every_dependency_points_to_a_real_node():
    graph = build_graph(make_plan(UNITS))
    known = {n.node_id for n in graph.nodes}
    for node in graph.nodes:
        for dep in node.requires:
            assert dep in known, f"{node.node_id} 依赖了不存在的 {dep}"


def test_build_waits_for_every_selected_unit():
    graph = build_graph(make_plan(UNITS))
    build = graph.by_id()['build']
    assert set(build.requires) == {f'{name}:{unit}' for name in ('lesson', 'media', 'interaction')
                                  for unit in UNITS} | {'chapter_summary:CH01', 'chapter_summary:CH02'}
    assert all(graph.order().index(dep) < graph.order().index('build') for dep in build.requires)


def test_lessons_follow_catalog_order_and_branches_depend_on_the_local_lesson():
    graph = build_graph(make_plan(UNITS))
    nodes = graph.by_id()
    for index, unit in enumerate(UNITS):
        assert nodes[f'media:{unit}'].requires == (f'lesson:{unit}',)
        assert nodes[f'interaction:{unit}'].requires == (f'lesson:{unit}',)
        expected = ('prepare', f'lesson:{UNITS[index - 1]}') if index else ('prepare',)
        assert nodes[f'lesson:{unit}'].requires == expected
    assert graph.order()[:2] == ('parse', 'prepare')
    assert graph.order()[-1] == 'build'


def test_no_unreachable_nodes():
    """每个节点都必须能从某个起点走到 —— 跑不到的节点是"看起来有计划"的假象。"""
    graph = build_graph(make_plan(UNITS))
    reachable = {n.node_id for n in graph.nodes if not n.requires}
    changed = True
    while changed:
        changed = False
        for node in graph.nodes:
            if node.node_id not in reachable and all(d in reachable for d in node.requires):
                reachable.add(node.node_id)
                changed = True
    assert reachable == {n.node_id for n in graph.nodes}


# ────────────────────────────────────────── 粒度与档位

def test_grain_of_each_canonical_stage():
    grains = {s.name: s.grain for s in CANONICAL_STAGES}
    assert grains == {'parse': GRAIN_BOOK, 'prepare': GRAIN_BOOK, 'lesson': GRAIN_UNIT,
                      'media': GRAIN_UNIT, 'interaction': GRAIN_UNIT,
                      'chapter_summary': GRAIN_CHAPTER, 'build': GRAIN_SCOPE}
    with pytest.raises(ContractError):
        stage("不存在的阶段")


def test_prepare_goal_only_builds_the_book_stages():
    """§4：`aifs prepare` 的目标天然是全书基础准备。"""
    graph = build_graph(make_plan(UNITS, goal=Goal.PREPARE))
    assert graph.order() == ('parse', 'prepare')


def test_until_truncates_and_is_marked():
    graph = build_graph(make_plan(UNITS), until="lesson")
    assert graph.truncated_at == "lesson"
    assert {n.stage for n in graph.nodes} == {'parse', 'prepare', 'lesson'}
    assert any("release_ready" in note for note in graph.notes)
    with pytest.raises(ContractError, match="不是一个阶段"):
        build_graph(make_plan(UNITS), until="没有这个阶段")



def test_cold_start_plan_cannot_be_graphed():
    """§6：run 要先校验并固定 scope，合法才继续 —— 冷启动计划不能建图。"""
    cold = ScopePlan(request_digest="sha256:" + "0" * 64, book_id="b", goal=Goal.DELIVER,
                     profile=Profile.RELEASE, selectors=Selectors(kind=SelectorKind.ALL),
                     resolved_scope=None, requires_preparation=True)
    with pytest.raises(ContractError, match="resolved_scope=None"):
        build_graph(cold)


def test_not_applicable_is_declared_per_stage():
    """§8：图与交互可以有"没有适用对象"的合法终态；**其它阶段不行**。"""
    allowed = {s.name for s in CANONICAL_STAGES if s.allow_not_applicable}
    assert allowed == {"interaction"}
    for spec in CANONICAL_STAGES:
        if spec.name in allowed:
            continue
        assert not spec.allow_not_applicable, f"{spec.name} 不该允许 not_applicable 当完成"


def test_unit_scope_request_and_chapter_scope_request_give_the_same_nodes_for_one_chapter():
    """`--units CH01-S01,CH01-S02` 与 `--chapters CH01` 在图**结构**上等价。

    这证明了 R01/R02 的另一半：CLI 与界面用不同的选择器表达同一个范围时，
    解析后的阶段、顺序、依赖一致。
    """
    by_units = build_graph(make_plan(("CH01-S01", "CH01-S02"), kind=SelectorKind.UNITS))
    by_chapter = build_graph(make_plan(("CH01-S01", "CH01-S02"), kind=SelectorKind.CHAPTERS))
    assert by_units.order() == by_chapter.order()
    assert by_units.digest() == by_chapter.digest()


def test_graph_version_is_recorded_for_new_graphs():
    """§6.3：缺 graph_version 视作 legacy；新图记录章小结版本。"""
    graph = build_graph(make_plan(("CH01-S01",)))
    assert graph.graph_version == GRAPH_VERSION == "11.0"
    assert graph.as_dict()["graph_version"] == "11.0"


def test_prepare_and_until_do_not_publish():
    """prepare／--until 一律不能伪装正式发布（§4.1）。"""
    prepare = build_graph(make_plan(UNITS, goal=Goal.PREPARE))
    assert "lesson" not in {n.stage for n in prepare.nodes}
    assert not prepare.as_dict().get("release_ready")
    cut = build_graph(make_plan(UNITS), until="lesson")
    assert cut.truncated_at == "lesson"
    assert "media" not in {n.stage for n in cut.nodes}
    assert any("未交付" in note or "release_ready" in note for note in cut.notes)

def test_only_complete_chapters_get_their_own_lesson_fan_in():
    from dataclasses import replace

    plan = replace(make_plan(("intro", "x", "y", "z", "part")),
                   chapter_units=(("CH01", ("intro", "x")), ("CH02", ("y", "z"))))
    graph = build_graph(ScopePlan.from_dict(plan.as_dict()))
    nodes = graph.by_id()
    assert nodes['chapter_summary:CH01'].requires == ('lesson:intro', 'lesson:x')
    assert nodes['chapter_summary:CH02'].requires == ('lesson:y', 'lesson:z')
    assert {n.node_id for n in graph.nodes if n.stage == 'chapter_summary'} == {
        'chapter_summary:CH01', 'chapter_summary:CH02'}
    assert 'chapter_summary:CH01' in nodes['build'].requires
    assert 'chapter_summary:CH02' in nodes['build'].requires
    assert 'build' not in build_graph(plan, until='chapter_summary').by_id()
