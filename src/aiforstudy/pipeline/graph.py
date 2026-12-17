"""One execution graph shared by single units, chapters and whole books.

Prepare book sources, then author and review lessons in textbook order.
Media and interactions can run while later lessons are being written.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..contracts.scope import ScopePlan
from ..errors import ContractError

GRAPH_VERSION = "11.0"

GRAIN_BOOK = "book"
GRAIN_UNIT = "unit"
GRAIN_CHAPTER = "chapter"
GRAIN_SCOPE = "scope"
GRAINS = (GRAIN_BOOK, GRAIN_UNIT, GRAIN_CHAPTER, GRAIN_SCOPE)


@dataclass(frozen=True)
class StageSpec:
    """一个阶段的声明。`requires` 写的是**阶段名**，实例化时才解析成节点 id。"""
    name: str
    grain: str
    requires: tuple[str, ...] = ()
    produces: tuple[str, ...] = ()
    required: bool = True
    in_prepare: bool = False          #: `aifs prepare` 走到这里为止
    #: 允许"经政策认可的 not_applicable"作为合法终态（§8：图与交互可以有
    #: "没有适用对象"的终态）。**其它阶段一律不允许用它冒充完成**（§9）。
    allow_not_applicable: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        if self.grain not in GRAINS:
            raise ContractError(f"阶段 {self.name!r} 的 grain 必须是 {GRAINS}，实际 {self.grain!r}")


#: **唯一**的阶段表。加一步只改这里。
CANONICAL_STAGES: tuple[StageSpec, ...] = (
    StageSpec("parse", GRAIN_BOOK, produces=("parse.mineru",), in_prepare=True,
              description="获取或按源哈希复用 MinerU 解析"),
    StageSpec("prepare", GRAIN_BOOK, ("parse",), ("parse.catalog",), in_prepare=True,
              description="形成权威目录、分节原文与习题区"),
    StageSpec("lesson", GRAIN_UNIT, ("prepare",), ("lesson.unit",),
              description="按教材顺序写审正文与媒体需求，登记通过的概念"),
    StageSpec("media", GRAIN_UNIT, ("lesson",), ("media.manifest",),
              description="编译需求，生成并审核成图与动画"),
    StageSpec("interaction", GRAIN_UNIT, ("lesson",), ("interaction.unit",),
              allow_not_applicable=True, description="按需生成并校验交互规格"),
    StageSpec("chapter_summary", GRAIN_CHAPTER, ("lesson",), ("chapter.summary",),
              description="整合本章全部正文，生成并核对实战小结和符号表"),
    StageSpec("build", GRAIN_SCOPE, ("lesson", "media", "interaction", "chapter_summary"), ("delivery.scope",),
              description="拼装离线阅读器并验收交付范围"),
)

STAGE_BY_NAME = {spec.name: spec for spec in CANONICAL_STAGES}
PREPARATION_STAGES = tuple(spec.name for spec in CANONICAL_STAGES if spec.in_prepare)


def stage(name: str) -> StageSpec:
    if name not in STAGE_BY_NAME:
        raise ContractError(f"没有 {name!r} 这个阶段；有的是：{list(STAGE_BY_NAME)}")
    return STAGE_BY_NAME[name]


@dataclass(frozen=True)
class Node:
    """图里的一个节点。`node_id` 形如 `prepare`、`lesson:CH03-S01`、`build`。"""
    node_id: str
    stage: str
    scope_key: str
    requires: tuple[str, ...] = ()
    required: bool = True
    allow_not_applicable: bool = False

    def as_dict(self) -> dict:
        return {"node_id": self.node_id, "stage": self.stage, "scope_key": self.scope_key,
                "requires": list(self.requires), "required": self.required,
                "allow_not_applicable": self.allow_not_applicable}


def lesson_order_edge(node: Node, dependency: str) -> bool:
    """A prior lesson orders dispatch; only its registry entries are inputs."""
    return node.stage == 'lesson' and dependency.startswith('lesson:')


@dataclass(frozen=True)
class ExecutionGraph:
    """一张可执行图。**同一份代码产出的图，作用域只体现在节点集合上。**"""
    nodes: tuple[Node, ...]
    goal: str
    profile: str
    scope_digest: str = ""
    truncated_at: str | None = None      #: `--until STAGE` 时停在哪一步
    notes: tuple[str, ...] = field(default_factory=tuple)
    #: 阶段图版本。**缺它 = legacy run**（§6.3）：不原地升级、不在同一个旧 run 里混新节点。
    graph_version: str = GRAPH_VERSION

    def by_id(self) -> dict[str, Node]:
        return {n.node_id: n for n in self.nodes}

    def order(self) -> tuple[str, ...]:
        """拓扑序（稳定）。同层按 `CANONICAL_STAGES` 顺序、再按 scope_key 排。"""
        nodes = self.by_id()
        rank = {spec.name: i for i, spec in enumerate(CANONICAL_STAGES)}
        done: list[str] = []
        seen: set[str] = set()
        remaining = dict(nodes)
        while remaining:
            ready = [n for n in remaining.values()
                     if all(r in seen or r not in nodes for r in n.requires)]
            if not ready:
                # 环：这在固定阶段表里不该发生，发生了就是表写错了
                raise ContractError(
                    f"阶段图里有环，无法排序：{[n.node_id for n in remaining.values()]}")
            ready.sort(key=lambda n: (rank.get(n.stage, 99), n.scope_key, n.node_id))
            for node in ready:
                seen.add(node.node_id)
                done.append(node.node_id)
                remaining.pop(node.node_id)
        return tuple(done)

    def dependents(self, node_id: str) -> tuple[str, ...]:
        return tuple(n.node_id for n in self.nodes if node_id in n.requires)

    def as_dict(self) -> dict:
        return {"graph_version": self.graph_version,
                "goal": self.goal, "profile": self.profile, "scope_digest": self.scope_digest,
                "truncated_at": self.truncated_at, "notes": list(self.notes),
                "nodes": [n.as_dict() for n in self.nodes],
                "order": list(self.order())}

    def digest(self) -> str:
        from ..core.digest import digest_of
        return digest_of({"graph_version": self.graph_version,
                          "goal": self.goal, "profile": self.profile,
                          "nodes": [n.as_dict() for n in self.nodes],
                          "truncated_at": self.truncated_at})


def build_graph(plan: ScopePlan, *, until: str | None = None) -> ExecutionGraph:
    """**只读**地把计划变成执行图。不建目录、不写产物、不调用任何服务。"""
    if plan.resolved_scope is None:
        raise ContractError(
            "计划还没有解析出范围（resolved_scope=None），无法建图 —— "
            "方案 §6：run 要先在 catalog 形成后校验并固定 scope，合法才继续。")

    stages = list(CANONICAL_STAGES)
    if until is not None:
        if until not in STAGE_BY_NAME:
            raise ContractError(
                f"--until 的取值 {until!r} 不是一个阶段；有的是：{list(STAGE_BY_NAME)}")
        cut = [s.name for s in CANONICAL_STAGES].index(until)
        stages = stages[:cut + 1]
    if plan.goal.value == "prepare":
        stages = [s for s in stages if s.in_prepare]
    terminal = PREPARATION_STAGES[-1] if plan.goal.value == 'prepare' else CANONICAL_STAGES[-1].name
    if until == terminal:
        until = None
    active = {s.name for s in stages}

    units = list(plan.resolved_scope)
    chapters = dict(plan.chapter_units)
    previous_unit = dict(zip(units[1:], units))
    nodes: list[Node] = []
    notes: list[str] = []

    def scope_for(spec: StageSpec) -> list[str]:
        if spec.grain == GRAIN_CHAPTER:
            return list(chapters)
        return units if spec.grain == GRAIN_UNIT else [spec.grain]

    def node_id(spec: StageSpec, scope: str) -> str:
        return f"{spec.name}:{scope}" if spec.grain in (GRAIN_UNIT, GRAIN_CHAPTER) else spec.name

    def resolve_requires(spec: StageSpec, scope: str) -> tuple[str, ...]:
        dependencies = []
        for name in spec.requires:
            if name not in active:
                continue
            upstream = STAGE_BY_NAME[name]
            if spec.grain == GRAIN_CHAPTER and upstream.grain == GRAIN_UNIT:
                scopes = chapters[scope]
            elif upstream.grain == spec.grain:
                scopes = [scope]
            else:
                scopes = scope_for(upstream)
            dependencies.extend(node_id(upstream, key) for key in scopes)
        return tuple(dependencies)

    for spec in stages:
        for scope in scope_for(spec):
            requires = resolve_requires(spec, scope)
            if spec.name == 'lesson' and scope in previous_unit:
                requires += (f'lesson:{previous_unit[scope]}',)
            nodes.append(Node(node_id=node_id(spec, scope), stage=spec.name, scope_key=scope,
                              requires=requires, required=spec.required,
                              allow_not_applicable=spec.allow_not_applicable))

    # ── 图闭合自检：**每个依赖都必须指向真实存在的节点**
    #    为什么值得一道断言：解析出的节点 id 拼错时（`render:scope`），
    #    `ready()` 会把不存在的依赖当成"已满足"，于是节点**提前执行**且不报错。
    #    这类错误不会被任何别的检查抓到 —— 产物照样有、退出码照样 0。
    known = {n.node_id for n in nodes}
    dangling = {n.node_id: [d for d in n.requires if d not in known]
                for n in nodes if any(d not in known for d in n.requires)}
    if dangling:
        raise ContractError(
            f"阶段图里有指向不存在节点的依赖（图不闭合）：{dangling}。"
            f"这通常意味着依赖解析把粒度搞错了（例如范围级节点去依赖某个具体章）。")
    # ── 可达性：每个节点都必须从某个"无依赖节点"可达（没有孤儿）
    roots = {n.node_id for n in nodes if not n.requires}
    if nodes and not roots:
        raise ContractError("阶段图里没有无依赖的起点节点 —— 表写错了")
    reachable = set(roots)
    changed = True
    while changed:
        changed = False
        for node in nodes:
            if node.node_id in reachable:
                continue
            if all(d in reachable for d in node.requires):
                reachable.add(node.node_id)
                changed = True
    orphans = sorted(known - reachable)
    if orphans:
        raise ContractError(f"阶段图里有不可达节点（永远跑不到）：{orphans}")

    if plan.goal.value == "prepare":
        notes.append("goal=prepare：只做全书基础准备；结果标为阶段完成、未交付，"
                     "**不获得 release_ready**（方案 §4）")
    if until is not None:
        notes.append(f"--until {until}：开发用早停；结果同样**不获得 release_ready**（方案 §4）")

    graph = ExecutionGraph(nodes=tuple(nodes), goal=plan.goal.value, profile=plan.profile.value,
                           scope_digest=plan.digest(), truncated_at=until, notes=tuple(notes))
    graph.order()                    # 建图时就检查无环（坏表不要等到跑起来才发现）
    return graph


def _distinct_stage_order(graph: ExecutionGraph) -> list[str]:
    seen: list[str] = []
    for node_id in graph.order():
        name = graph.by_id()[node_id].stage
        if name not in seen:
            seen.append(name)
    return seen


def graphs_equivalent_for_scope(a: ExecutionGraph, b: ExecutionGraph) -> bool:
    """两张图在"阶段顺序"上是否一致（作用域可以不同）。

    用来证明 R02：单章 / 多章 / 整本**只改变 scope**，不改变执行顺序。

    ⚠️ 比的是**去重后的阶段顺序**，不是整个节点序列。第一版比了完整序列，于是
    "一章 vs 两章"必然不相等（`render` 出现两次而不是一次）—— 那是**作用域差异**，
    不是**顺序差异**。把两者混在一起，这条判据就永远为假，也就等于没有判据
    （本包的 `tests/contracts/test_m2_graph.py` 当场把它抓了出来）。

    去重后仍然是一条有意义的判据：谁把 `build` 挪到 `media` 前面，序列立刻不同。
    """
    return _distinct_stage_order(a) == _distinct_stage_order(b)


def stage_relative_order(graph: ExecutionGraph) -> tuple[tuple[str, str, bool], ...]:
    """阶段两两之间的先后关系 —— 比"去重序列"更细的一层判据。

    跨作用域比较这个集合，能证明"没有哪一步因为作用域不同而换了位置"，
    而不只是"首次出现的顺序一样"。
    """
    first: dict[str, int] = {}
    for idx, node_id in enumerate(graph.order()):
        name = graph.by_id()[node_id].stage
        first.setdefault(name, idx)
    out = []
    for s1 in sorted(first):
        for s2 in sorted(first):
            if s1 != s2:
                out.append((s1, s2, first[s1] < first[s2]))
    return tuple(out)


__all__ = ["GRAIN_BOOK", "GRAIN_UNIT", "GRAIN_CHAPTER", "GRAIN_SCOPE", "GRAINS",
           "StageSpec", "CANONICAL_STAGES", "STAGE_BY_NAME", "stage", "Node",
           "PREPARATION_STAGES",
           "ExecutionGraph", "build_graph", "graphs_equivalent_for_scope",
           "stage_relative_order"]
