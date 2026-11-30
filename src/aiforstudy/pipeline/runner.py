"""执行器：按图跑，**结构化地**成功与失败。

方案 §9 是这一模块的规格书：

> `execution_state = succeeded | cached | blocked | failed | cancelled | not_applicable`
> `quality_state   = accepted | needs_review | rejected | not_checked`
> …… required 阶段必须 succeeded/cached 且 accepted。
> `not_applicable` 只能由明确政策与证据产生，不允许"缺工具/没运行"冒充。

> final.json 始终包含 status、goal、profile、scope、release_ready、失败阶段与恢复建议。
> **同一阶段失败不得继续拿上趟输出作为本次输入**；无依赖关系的其他所选章可以继续完成
> 候选产物，但整体范围不能发布。**失败时不自动缩小用户指定的范围。**

最后这三句决定了两件事：

1. **失败要沿依赖传播**：一个单元挂了，它的下游标 `blocked`，**不能**拿旧输出接着跑；
2. **失败不要一刀切**：与它无依赖关系的其他章照常完成候选产物（这样才能"部分可恢复"），
   但整体 `release_ready` 必须是 false。

并行度、取消检查点、预算护栏都在这里收口；阶段实现本身不碰这些。
"""
from __future__ import annotations

import json as _json
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from pathlib import Path
from ..contracts.enums import ExecutionState, QualityState
from ..contracts.stage import StageResult
from ..blocks.concepts.registry import ConceptRegistry, FILENAME
from ..core.digest import digest_file, digest_of
from ..core.review_mode import review_enabled, review_override
from ..errors import (EXIT_BUDGET, EXIT_CANCELLED, EXIT_OK, EXIT_QUALITY, EXIT_USAGE,
                      AifsError, BudgetExceeded, Cancelled, ContractError)
from .events import (KIND_BUDGET_STOP, KIND_RUN_FINISHED, KIND_RUN_STARTED,
                     KIND_STAGE_BLOCKED, KIND_STAGE_CACHED, KIND_STAGE_FAILED,
                     KIND_STAGE_FINISHED, KIND_STAGE_SKIPPED, KIND_STAGE_STARTED)
from .events import KIND_NOTE
from .network_gate import NETWORK_PAUSE_REASON
from .graph import GRAPH_VERSION, ExecutionGraph, Node, dispatch_quality_gate, lesson_order_edge
from .execution_control import ExecutionScope
from .services import Services, StageContext
from .state import NodeState, RunStore

#: 一个节点的输入指纹版本：阶段实现或输入口径变了就要动它，否则会错误复用
RUN_USAGE_STAGE = "__run__"          # 运行汇总在账本里的 stage 名（与各阶段的模型调用区分开）

STAGE_VERSION = "2.1"


@dataclass
class RunResult:
    run_id: str
    book_id: str
    goal: str
    profile: str
    status: str
    exit_code: int
    scope_accepted: bool = False
    release_ready: bool = False
    publication: dict = field(default_factory=dict)
    preview_available: bool = False
    partial: bool = False
    execution_counts: dict[str, int] = field(default_factory=dict)
    quality_counts: dict[str, int] = field(default_factory=dict)
    quality_overrides: dict[str, dict] = field(default_factory=dict)
    failed_nodes: list[str] = field(default_factory=list)
    blocked_nodes: dict[str, str] = field(default_factory=dict)
    truncated_at: str | None = None
    failure_stage: str | None = None
    recovery_hint: str = ""
    elapsed_seconds: float = 0.0
    #: 这次运行**用的是哪一份**返修／预算策略（`config/execution.json` 的路径，
    #: 或 `"builtin-defaults"`），以及它的内容摘要。
    #
    # ⚠️ 为什么要进运行记录：验收与复现时最该能回答的问题之一就是
    # "这次跑的是**受版本控制的策略文件**，还是**代码里的兜底默认值**"。
    # 以前这一条只能靠"看工作区里有没有那个文件"去推断，**运行记录本身不作证**。
    # `budget.py` 早就把 `policy_source` 设在策略对象上了，只是没有出口。
    policy_source: str = ""
    policy_digest: str = ""
    review_enabled: bool = True
    review_status: str = "not_run"

    def as_dict(self) -> dict:
        return {"run_id": self.run_id, "book_id": self.book_id, "goal": self.goal,
                "profile": self.profile, "status": self.status, "exit_code": self.exit_code,
                "scope_accepted": self.scope_accepted, "release_ready": self.release_ready,
                "publication": dict(self.publication),
                "execution_counts": dict(self.execution_counts),
                "quality_counts": dict(self.quality_counts),
                "quality_overrides": dict(self.quality_overrides),
                'preview_available': self.preview_available, 'partial': self.partial,
                "failed_nodes": list(self.failed_nodes),
                "blocked_nodes": dict(self.blocked_nodes),
                "truncated_at": self.truncated_at, "failure_stage": self.failure_stage,
                "recovery_hint": self.recovery_hint,
                "elapsed_seconds": round(self.elapsed_seconds, 3),
                "policy_source": self.policy_source, "policy_digest": self.policy_digest,
                'review_enabled': self.review_enabled, "review_status": self.review_status}


def _satisfies(node: Node, state: NodeState | None, *, consumer: Node | None = None) -> bool:
    """一个依赖是否"满足"。**不满足就传播阻断**，不拿旧输出接着跑。"""
    if state is None:
        return False
    if consumer is not None and lesson_order_edge(consumer, node.node_id):
        return state.execution_state in (ExecutionState.SUCCEEDED, ExecutionState.CACHED,
                                         ExecutionState.FAILED, ExecutionState.BLOCKED)
    from .graph import stage
    if (consumer is not None and consumer.stage == 'render'
            and node.stage in stage('render').requires
            and state.execution_state in (ExecutionState.FAILED, ExecutionState.BLOCKED)):
        # Terminal local failure is data for the reader's missing-object list.
        # It does not authorize generation from the failed content.
        return True
    if state.execution_state in (ExecutionState.SUCCEEDED, ExecutionState.CACHED):
        return True
    # 只有声明允许的阶段才能用"经政策认可的 not_applicable"当合法终态
    return (state.execution_state is ExecutionState.NOT_APPLICABLE
            and node.allow_not_applicable)


class Runner:
    """执行一张图。**同一个 Runner 服务单章/多章/整本**（差异只在图里有多少节点）。"""

    def __init__(self, services: Services, graph: ExecutionGraph, store: RunStore, *,
                 resume: bool = False,
                 initial_completed: set[str] | None = None) -> None:
        if graph.graph_version != GRAPH_VERSION:
            raise ContractError(f"旧图只读；Runner 只执行 graph {GRAPH_VERSION}")
        self.services = services
        self.graph = graph
        self.store = store
        self.resume = resume
        recorded = store.load_state()
        if resume:
            self._validate_restored_paths(recorded)
        if 'review_enabled' not in recorded:
            recorded = store.save_state({**recorded, 'review_enabled': review_enabled(services.workspace)})
        self._review_enabled = recorded['review_enabled']
        if type(self._review_enabled) is not bool:
            raise ContractError('run state requires a boolean review_enabled')
        self.initial_completed = set(initial_completed or ())
        #: 派发前的额度预约估算。默认 0（真正的估算在 M6 接账本后给出）
        self.services.store = store
        self.services.control.bind(store.root / "execution.json", run_id=store.run_id,
                                   require_existing=resume)
        gate = getattr(self.services.control, 'network_gate', None)
        if gate is not None and gate.observer is None:
            gate.observer = self._network_event
        #: 本次运行里**真的重新执行过**的节点（不是复用来的）。
        #: 为什么需要它：内容寻址的复用只比"字节是否一致"。当上游产物被人改过、
        #: 而它自己的阶段又把文件**重新生成回同样的字节**时，下游看到的输入与上次
        #: 完全一致，于是会被判为可复用 —— 但"上游刚刚真的重跑过"这件事本身
        #: 就是下游必须重新核验的理由（§9：最终证据不能掩盖变化的输入或产物）。
        #: 实测抓到的就是这一条：改 `products/figures/<单元>.json` 之后 figures 自己
        #: 重跑并写回原内容，audit 随即被判 `cached`（`assert 'cached' != 'cached'`）。
        self._rerun_nodes: set[str] = set()
        self._lock = threading.RLock()
        self._states: dict[str, NodeState] = {}
        self._blocked_reason: dict[str, str] = {}
        self._cancelled_nodes: list[str] = []
        self._budget_stop_reason = ""
        #: 请求与计划在开跑时**读一次**：阶段拿到的必须是这一次冻结的那一份，
        #: 不能让每个阶段各自去读文件（那会在并行下读到不同的东西）。
        self._request_obj = None
        self._plan_obj = None
        self._input_snapshot: dict = {}

    def _validate_restored_paths(self, recorded):
        """Reject stale location authority before binding or rewriting any journal.

        Imported sources may intentionally be external. Their authority comes
        from this Runner's current book context/registry, never from old state.
        Historical products have no such exception: they belong to this run.
        """
        from .stage_io import _repo_root
        from ..core.resource_files import safe_relative_path
        context = self.services.context
        imported = self.services.registry.resolve(context.book_id)
        roots = [self.store.root, self._runtime_package_root(),
                 _repo_root()/'blocks', _repo_root()/'lib']
        for current in (context, imported):
            roots.extend(getattr(current, name) for name in ('parse','lessons','audit','problems'))
            roots.extend(source.path for source in current.sources)
        allowed = tuple(Path(root).resolve() for root in roots)

        def require_input(value):
            if not isinstance(value, str) or not value:
                raise ContractError('恢复 input path 缺失或无效')
            path = Path(value)
            if not path.is_absolute():
                if not safe_relative_path(value):
                    raise ContractError('恢复相对 input path 越出当前运行')
                path = self.store.work/path
            if not any(path.resolve().is_relative_to(root) for root in allowed):
                raise ContractError('恢复 input path 不属于当前运行或当前登记输入；拒绝读取旧副本')
            # A declared directory is hashed recursively. A nested link must
            # not smuggle another run's bytes into an otherwise allowed tree.
            if path.is_dir():
                for child in path.rglob('*'):
                    if child.is_symlink() and not any(child.resolve().is_relative_to(root) for root in allowed):
                        raise ContractError('恢复 input path 目录含越界符号链接')

        nodes = recorded.get('nodes') or {}
        if not isinstance(nodes, dict):
            raise ContractError('恢复节点记录不是对象')
        for node in nodes.values():
            if not isinstance(node, dict):
                raise ContractError('恢复节点记录不是对象')
            for output in node.get('outputs') or ():
                if not isinstance(output, dict):
                    raise ContractError('恢复产物引用不是对象')
                self.store.require_local_output(output.get('path'))
            declared, digests = node.get('input_files') or (), node.get('input_digests') or {}
            if not isinstance(declared, (list, tuple)) or not isinstance(digests, dict):
                raise ContractError('恢复 input_files/input_digests 不是路径集合')
            for value in (*declared, *digests):
                require_input(value)

    # ── 输入指纹：变化就该重跑
    @staticmethod
    def _tree_digest(path: Path) -> str:
        """Hash file contents and relative names; missing inputs remain explicit."""
        path = Path(path)
        if path.is_file():
            return digest_file(path)
        if not path.is_dir():
            return "missing"
        return digest_of({str(p.relative_to(path)): digest_file(p)
                          for p in sorted(path.rglob("*")) if p.is_file()
                          and "__pycache__" not in p.parts
                          and p.suffix not in (".pyc", ".pyo")})

    @staticmethod
    def _runtime_tree_digest(root: Path) -> str:
        """Hash shipped code/assets by relative name, excluding generated build/cache files."""
        skipped = {'__pycache__', '.git', '.cache', '.pytest_cache', '.mypy_cache',
                   '.ruff_cache', 'build', 'dist', 'node_modules', '_legacy_tree'}
        suffixes = {'.py', '.pyi', '.json', '.toml', '.cfg', '.ini', '.md', '.txt',
                    '.js', '.mjs', '.cjs', '.css', '.html', '.svg', '.png', '.jpg',
                    '.jpeg', '.webp', '.gif', '.woff', '.woff2', '.ttf', '.otf',
                    '.wasm', '.glsl', '.vert', '.frag'}
        root = Path(root)
        if not root.is_dir():
            return 'missing'
        return digest_of({p.relative_to(root).as_posix(): digest_file(p)
            for p in sorted(root.rglob('*')) if p.is_file() and p.suffix.lower() in suffixes
            and not any(part in skipped or part.endswith(('.egg-info', '.dist-info'))
                        for part in p.relative_to(root).parts)})

    def _runtime_identity(self) -> dict:
        """The workspace contains book data; the active install owns implementations.

        Hash the whole small runtime conservatively: audit consumes lesson validators,
        preparation calls parse helpers, and stages share lib/vendor code. Keeping three
        logical roots also makes equivalent checkout and wheel layouts comparable.
        """
        from importlib.metadata import PackageNotFoundError, version
        from .stage_io import _repo_root
        adapters = _repo_root()
        package = Path(__file__).resolve().parents[1]
        dependencies = {}
        for name in ('numpy', 'sympy', 'matplotlib', 'pillow', 'pymupdf', 'pypdf',
                     'pdfplumber', 'pydantic', 'jsonschema', 'schemdraw'):
            try:
                dependencies[name] = version(name)
            except PackageNotFoundError:
                dependencies[name] = 'unavailable'
        return {'aiforstudy': self._runtime_tree_digest(package),
                'adapters.blocks': self._runtime_tree_digest(adapters / 'blocks'),
                'adapters.lib': self._runtime_tree_digest(adapters / 'lib'),
                'python': {'implementation': sys.implementation.name,
                           'version': list(sys.version_info[:3])},
                'dependencies': dependencies}

    @staticmethod
    def _runtime_package_root() -> Path:
        return Path(__file__).resolve().parents[1]

    def _stage_runtime_identity(self, stage_name: str) -> dict:
        from .runtime_dependencies import COMMON, STAGE_PACKAGE_PATHS, STAGE_ADAPTER_PATHS
        from .stage_io import _repo_root
        global_env = self._runtime_identity()
        package, adapters = self._runtime_package_root(), _repo_root()
        paths = COMMON + STAGE_PACKAGE_PATHS.get(stage_name, ())
        # Declared implementation inputs are mandatory shipped code, unlike
        # optional book artifacts. A missing file must never become a stable
        # "missing" cache key and silently bless results from a broken install.
        for kind, root, names in (('package', package, paths),
                ('adapters', adapters, STAGE_ADAPTER_PATHS.get(stage_name, ()))):
            for name in names:
                if not (root / name).exists():
                    raise ContractError(f'missing declared runtime component for {stage_name}: {kind}/{name}')
        return {
            "package": {p: (self._runtime_tree_digest(package / p) if (package / p).is_dir()
                           else self._tree_digest(package / p)) for p in paths},
            "adapters": {p: self._runtime_tree_digest(adapters / p) if (adapters / p).is_dir()
                            else self._tree_digest(adapters / p)
                         for p in STAGE_ADAPTER_PATHS.get(stage_name, ())},
            "python": global_env["python"], "dependencies": global_env["dependencies"]}

    def _stage_snapshot(self, node: Node) -> dict:
        from .runtime_dependencies import STAGE_ROLES
        snapshot = {k:v for k,v in self._input_snapshot.items() if k not in ("runtime", "configuration")}
        from ..core.jsonio import read_json_soft
        def config(name):
            return read_json_soft(self.services.workspace.config / name) or {}
        models = config("models.json")
        roles = STAGE_ROLES.get(node.stage, ())
        snapshot["configuration"] = {
            "models": ({**{k:v for k,v in models.items() if k != "roles"},
                       "roles": {role:(models.get("roles") or {}).get(role) for role in roles}}
                       if roles else {k:v for k,v in models.items() if k != "roles"}),
            "capabilities": (config("capabilities.json")
                             if node.stage in ("media_plan","figures","audit","interaction","render") else {}),
            "repair_policy": (config("execution.json")
                              if node.stage in ("lesson","text_audit","media_plan","figures","audit","interaction","render") else {})}
        snapshot["runtime"] = self._stage_runtime_identity(node.stage)
        if node.stage in ('lesson', 'text_audit', 'media_plan', 'figures', 'audit',
                          'interaction', 'render', 'delivery'):
            snapshot['configuration']['review_enabled'] = self._review_enabled
        from .runtime_dependencies import INTERACTION_CAPABILITY_CONSUMERS
        if node.stage in INTERACTION_CAPABILITY_CONSUMERS:
            from .interaction_runtime import interaction_runtime_inputs
            capability_ctx = StageContext(node=node, request=self._request_obj, plan=self._plan_obj,
                workspace=self.services.workspace, context=self.services.context, services=self.services)
            snapshot["interaction_runtime"] = interaction_runtime_inputs(capability_ctx)
        if node.stage in ("lesson", "text_audit", "media_plan"):
            from ..blocks.content.content_policy import PROFILE_PATH
            snapshot["learner_profile_resource"] = self._tree_digest(PROFILE_PATH)
        if node.stage in ('lesson', 'render'):
            units = []
            for author in self.graph.nodes:
                if author.stage != 'lesson':
                    continue
                if node.stage == 'lesson' and author.scope_key == node.scope_key:
                    break
                units.append(author.scope_key)
            if node.stage == 'render':
                chapter_units = [i for i, unit in enumerate(units) if unit.split('-', 1)[0] == node.scope_key]
                units = units[:chapter_units[-1] + 1] if chapter_units else []
            # Hash only the visible prefix. A later append must not evict any
            # earlier lesson or chapter from the cache.
            registry = ConceptRegistry.load(self._store_root() / 'products' / FILENAME)
            snapshot['concept_registry'] = digest_of(registry.through(units))
        if node.stage == "figures" and self.graph.graph_version == GRAPH_VERSION:
            snapshot["media_resources"] = self._media_resource_identities(node)
        return snapshot

    def _media_resource_identities(self, node: Node) -> dict:
        """Resolve renderer identities before the outer node can be cached.

        Reuse the backend's real per-resource identities, including browser/fonts
        and the animation worker's interpreter/native-tool/isolation probe. A
        failed probe changes the input identity; the stage then reports its normal
        structured blocked result instead of inheriting yesterday's approval.
        """
        from ..core.jsonio import read_json_soft
        from . import media_stages
        from .services import reraise_control_error
        path = self._store_root() / "products/media_plan" / f"{node.scope_key}.json"
        plan = (read_json_soft(path) or {}).get("payload") or {}
        requests = plan.get("requests") or []
        if not requests:
            return {}
        ctx = StageContext(node=node, request=self._request_obj, plan=self._plan_obj,
                           workspace=self.services.workspace, context=self.services.context,
                           services=self.services)
        identities = {}
        try:
            capabilities = media_stages._capabilities(ctx)
            for request in requests:
                identities[request['request_id']] = media_stages.resource_dependencies(ctx, request, capabilities)
        except Exception as exc:
            reraise_control_error(exc)
            identities["unavailable"] = {"type": type(exc).__name__, "reason": str(exc)}
        return identities

    def _snapshot_inputs(self) -> dict:
        context = self.services.context
        # Preparation replaces context.parse with a derived run-local copy.
        # Imported input identity must stay stable across that transition;
        # stage input_files and upstream output digests track the derived bytes.
        imported = self.services.registry.resolve(context.book_id)
        return {
            "book_id": context.book_id, "book_revision": context.revision,
            "sources": [{"kind": source.kind, "declared_hash": source.sha256,
                         "actual_hash": self._tree_digest(source.path)}
                        for source in context.sources],
            "parse": self._tree_digest(imported.parse),
            "prior_lessons": self._tree_digest(context.lessons),
            "prior_audit": self._tree_digest(context.audit),
            "problems": self._tree_digest(context.problems),
            "configuration": self._tree_digest(self.services.workspace.config),
            "runtime": self._runtime_identity(),
        }

    def _cache_plan_identity(self) -> dict:
        identity = self._plan_obj.identity()
        # Preparation tasks describe remaining work, not generation inputs.
        for name in ('request_digest', 'requires_preparation', 'preparation'):
            identity.pop(name, None)
        return identity

    def inputs_digest(self, node: Node, *, recorded_upstream: bool = False,
                      exclude_deps: tuple = ()) -> str:
        impl = self.services.stages.get(node.stage)
        module_name=getattr(impl,"__module__",type(impl).__module__)
        module_path=getattr(sys.modules.get(module_name),"__file__",None)
        implementation={"module":module_name,
                        "name":getattr(impl,"__qualname__",type(impl).__qualname__),
                        "cache_version":getattr(impl,"cache_version",None)}
        upstream = {}
        for dep in node.requires:
            if dep in exclude_deps or lesson_order_edge(node, dep):
                continue
            state = self._states.get(dep)
            upstream[dep] = None if state is None else {
                "inputs_digest": state.inputs_digest,
                "outputs": [{"kind": raw.get("kind"),
                             "logical_key": raw.get("logical_key"),
                             "schema_version": raw.get("schema_version"),
                             "producer_stage": raw.get("producer_stage"),
                             "content_digest": (raw.get("content_digest") if recorded_upstream
                                                else self._tree_digest(Path(raw["path"])))}
                            for raw in state.outputs],
            }
        plan_identity = self._cache_plan_identity()
        generation_request = self._request_obj.as_dict()
        for name in ("budget", "parallelism", "resume", "idempotency_key"):
            generation_request.pop(name, None)
        return self.store.node_inputs_digest(
            node.node_id, stage_version=STAGE_VERSION,
            inputs={"plan_digest": digest_of(plan_identity),
                    "generation_request": generation_request,
                    "source_snapshot": self._stage_snapshot(node),
                    "scope_key": node.scope_key, "upstream": upstream,
                    "implementation": implementation,
                    "implementation_module": (self._tree_digest(Path(module_path))
                                              if module_path else "unavailable")})

    def _store_root(self) -> Path:
        from .work_paths import store_root
        return store_root(getattr(self.services,'workspace',None),self.store)

    def _resolve_declared(self, rel: str) -> Path:
        path = Path(rel)
        return path if path.is_absolute() else self._store_root() / path

    def _declared_inputs_unchanged(self, node: Node) -> bool:
        """阶段声明的"实际读过的文件"是否还是当初那一版（重新读盘核对）。"""
        state = self._states.get(node.node_id)
        if state is None:
            return True
        recorded = dict(getattr(state, "input_digests", None) or {})
        if not recorded:
            return True
        for rel, digest in recorded.items():
            if self._tree_digest(self._resolve_declared(rel)) != digest:
                return False
        return True

    def _record_declared_inputs(self, node: Node, result) -> None:
        """记下阶段声明的"实际读过的文件"，以及**证书相关指纹**（供 resume 时校验）。"""
        state = self._states.get(node.node_id)
        if state is None:
            return
        declared = tuple(str(x) for x in (getattr(result, "input_files", ()) or ()))
        if not declared:
            self.store.update_node(state)
            return
        state.input_files = declared
        # 摘要也一并记下：比对发生在**复用判断**里（见 `_declared_inputs_unchanged`），
        # 而**不**进主输入指纹 —— 第一次跑的时候阶段还没声明，指纹里加它就等于
        # "每次 resume 都算不一致"，那会把正常的复用全部打掉（实测：6 → 9 failed）。
        state.input_digests = {rel: self._tree_digest(self._resolve_declared(rel))
                               for rel in declared}
        self.store.update_node(state)

    # ── 主循环
    def run(self) -> RunResult:
        from ..blocks.visual.worker import worker_concurrency
        from ..core.resource_files import resource_run_root
        with (resource_run_root(self.store.root), review_override(self._review_enabled),
              worker_concurrency(self.services.control.policy.render['max_concurrent_workers'])):
            return self._run_bound()

    def _run_bound(self) -> RunResult:
        started = self.services.wall_clock()
        nodes = self.graph.by_id()
        self.services.assert_profile_allows_real_services()
        self._request_obj = self._load_request()
        self._plan_obj = self._load_plan()
        self._input_snapshot = self._snapshot_inputs()
        from ..core.jsonio import write_json_atomic
        write_json_atomic(self.store.root / "graph.json", self.graph.as_dict())
        self.store.set_status("running")
        self.store.emit(KIND_RUN_STARTED, message=f"{self.graph.goal}/{self.graph.profile}",
                        data={"nodes": len(nodes), "truncated_at": self.graph.truncated_at})

        # 已有状态（恢复时）
        self._states = self.store.node_states() if self.resume else {}
        invalid_completed = self.initial_completed - self._states.keys()
        if invalid_completed:
            raise ContractError(f"已完成前缀缺运行记录：{sorted(invalid_completed)}")

        pending = {nid: node for nid, node in nodes.items()
                   if nid not in self.initial_completed}
        running: dict = {}
        in_flight: set[str] = set()
        unit_order = {node.scope_key: index for index, node in enumerate(
            node for node in self.graph.nodes if node.stage == 'lesson')}

        long_media = {'figures', 'interaction'}

        def dispatch_order(item):
            _, node = item
            # Publish a review receipt and start local media as soon as possible.
            priority = 0 if node.stage == 'text_audit' else (
                1 if node.stage in {'media_plan', 'audit', 'render', 'delivery'} else 2)
            return (priority, unit_order.get(node.scope_key, -1), node.node_id)

        def ready(node: Node) -> bool:
            return all(dep not in pending for dep in node.requires)

        def dependency_unsatisfied(node: Node) -> str | None:
            for dep in node.requires:
                if dep not in nodes:
                    continue
                state = self._states.get(dep)
                if not _satisfies(nodes[dep], state, consumer=node):
                    why = (state.error or {}).get("reason") if state and state.error else "未完成"
                    return f"上游 {dep} 不满足（{why}）"
                gate = dispatch_quality_gate(node.stage, nodes[dep].stage)
                allowed_na = bool(state and state.execution_state == ExecutionState.NOT_APPLICABLE
                                  and nodes[dep].allow_not_applicable)
                if gate and not allowed_na and (state.quality_state.value if state else "") != gate:
                    # **边级**质量门（§4.1）：只有显式声明了门的那条边才拦。
                    # 为什么不是"上游全都必须 accepted"：教案 needs_review 时**应该**
                    # 能进 text_audit（进得去才查得出问题），但图不能在未过正文门的
                    # 教案上开画。声明式的门让这两种情况互不牵连。
                    return (f"上游 {dep} 的质量态是 "
                            f"{state.quality_state.value if state else '未完成'}，"
                            f"而 {node.stage} 要求这条边达到 {gate}（边级质量门）")
            return None

        pool = ThreadPoolExecutor(max_workers=self.services.control.policy.parallelism)
        try:
            while pending or running:
                # 1) 取消 → 不再派发
                if self.services.cancel.cancelled:
                    for nid, node in list(pending.items()):
                        if nid in in_flight:
                            continue
                        self._mark(nid, node, ExecutionState.CANCELLED,
                                   error={"reason": self.services.cancel.reason})
                        self._cancelled_nodes.append(nid)
                        self.store.emit(KIND_STAGE_SKIPPED, stage=node.stage, node_id=nid,
                                        scope_key=node.scope_key, message="因取消未开始")
                        pending.pop(nid)

                # 1b) 网络（修改计划 N）：断网期间不派发；连续断网超上限 → 按取消路径安全停止
                gate = getattr(self.services.control, 'network_gate', None)
                if gate is not None and gate.paused and not self.services.cancel.cancelled:
                    self.services.cancel.cancel(gate._pause_message())
                network_down = gate is not None and gate.outage and bool(running)
                self._publish_run_status(pending, in_flight, network_down)

                # 2) 派发就绪节点
                dispatched = False
                for nid, node in ([] if network_down else sorted(list(pending.items()), key=dispatch_order)):
                    if self.services.cancel.cancelled:
                        break
                    if nid in in_flight or not ready(node):
                        continue
                    why = dependency_unsatisfied(node)
                    if why:
                        # 依赖没满足 → **不拿旧输出接着跑**（§9）
                        self._mark(nid, node, ExecutionState.BLOCKED, error={"reason": why})
                        self._blocked_reason[nid] = why
                        self.store.emit(KIND_STAGE_BLOCKED, stage=node.stage, node_id=nid,
                                        scope_key=node.scope_key, message=why)
                        pending.pop(nid)
                        dispatched = True
                        continue
                    # 恢复：输入指纹一致 + 输出仍对得上 → 复用，不重跑
                    digest = self.inputs_digest(node)
                    previous = self._states.get(nid)
                    upstream_reran = any(dep in self._rerun_nodes and not lesson_order_edge(node, dep)
                                         for dep in node.requires)
                    # 声明过的输入文件被改过 → 不许复用（它在输出清单之外，别的检查看不见）
                    declared_ok = self._declared_inputs_unchanged(node)
                    # 用户 2026-10-20 定：上次审核因传输失败没做完（REVIEW_INCOMPLETE）→ 续跑时补审，不复用。
                    review_incomplete = previous is not None and any(
                        isinstance(f, dict) and f.get('code') == 'REVIEW_INCOMPLETE' for f in (previous.findings or []))
                    if (self.resume and previous is not None and not upstream_reran
                            and declared_ok and not review_incomplete
                            and self.store.reusable(previous, inputs_digest=digest)):
                        if node.stage == 'lesson':
                            self._restore_cached_concepts(node, previous)
                        self._mark(nid, node, ExecutionState.CACHED,
                                   inputs_digest=digest,
                                   outputs=list(previous.outputs),
                                   quality_state=previous.quality_state,
                                   attempt=previous.attempt, findings=list(previous.findings),
                                   error=previous.error, usage_ref=previous.usage_ref,
                                   started_at=previous.started_at)
                        self.store.emit(KIND_STAGE_CACHED, stage=node.stage, node_id=nid,
                                        scope_key=node.scope_key,
                                        message="输入未变，复用")
                        pending.pop(nid)
                        dispatched = True
                        continue
                    if len(running) >= self.services.control.policy.parallelism:
                        break
                    policy = self.services.control.policy
                    parallelism = policy.parallelism
                    text_stages = {'lesson', 'text_audit'}
                    if (node.stage in text_stages and policy.content_parallelism
                            and sum(n.stage in text_stages for _, n in running.values())
                                    >= policy.content_parallelism):
                        # Text depends on earlier reviewed units; keep its pace bounded.
                        continue
                    if (node.stage in long_media and parallelism > 1
                            and any(n.stage in text_stages for n in pending.values())
                            and sum(n.stage in long_media for _, n in running.values()) >= parallelism - 1):
                        # A media stage may contain several long model/render
                        # attempts. Leave workers for pending text (including
                        # repairs), then release them when all text is finished.
                        continue
                    future = pool.submit(copy_context().run, self._execute, node, digest)
                    running[future] = (nid, node)
                    in_flight.add(nid)
                    dispatched = True
                if not running:
                    if not dispatched:
                        break
                    continue

                # 3) 收集结果
                done, _ = wait(list(running), timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    nid, node = running.pop(future)
                    in_flight.remove(nid)
                    try:
                        future.result()
                    except BudgetExceeded as exc:
                        self._stop_for_budget(node, exc)
                        self._mark(nid, node, ExecutionState.FAILED,
                                   error={"reason": str(exc), "type": type(exc).__name__})
                    except Cancelled as exc:
                        self._mark(nid, node, ExecutionState.CANCELLED,
                                   error={"reason": str(exc)})
                        self._cancelled_nodes.append(nid)
                    except AifsError as exc:
                        self._mark(nid, node, ExecutionState.FAILED,
                                   error={"reason": str(exc), "type": type(exc).__name__})
                        self.store.emit(KIND_STAGE_FAILED, stage=node.stage, node_id=nid,
                                        scope_key=node.scope_key, message=str(exc))
                    except Exception as exc:                      # noqa: BLE001
                        self._mark(nid, node, ExecutionState.FAILED,
                                   error={"reason": f"{type(exc).__name__}: {exc}"})
                        self.store.emit(KIND_STAGE_FAILED, stage=node.stage, node_id=nid,
                                        scope_key=node.scope_key,
                                        message=f"{type(exc).__name__}: {exc}")
                    pending.pop(nid, None)
                    # 只有**真的执行过**的节点才进这个集合（复用来的不算）：
                    # 它的下游必须重新核验，理由见 `_rerun_nodes` 的说明。
                    self._rerun_nodes.add(nid)
        finally:
            pool.shutdown(wait=True)

        return self._finish(started)

    def _restore_cached_concepts(self, node, state):
        # Verified immutable lesson receipts suffice to restore a missing add
        # without another model call or a second registry format.
        from .content_stages import register_reviewed_concepts
        from ..core.jsonio import read_json
        for output in state.outputs:
            if output.get('kind') == 'lesson.unit':
                lesson = read_json(output['path'])['payload']
                review = (lesson.get('review') or {}).get('review_outcome')
                if review:
                    register_reviewed_concepts(self._store_root() / 'products', node.scope_key,
                                               lesson['content'], review)
                break

    def _network_event(self, event, fields):
        """Record outage/probe/recovery notes; observers never alter the run."""
        labels = {'outage_started': '网络中断：暂停派发，开始探测', 'probe_failed': '网络探测仍失败',
                  'recovered': '网络已恢复：原请求重发，继续派发', 'paused': '连续断网超上限：整轮安全暂停'}
        self.store.emit(KIND_NOTE, message=labels.get(event, event), network_event=event, **fields)

    # ── 单节点执行
    def _stop_for_budget(self, node: Node, exc: BudgetExceeded) -> None:
        """Stop the existing scheduler/workers without resetting any attempt ledger."""
        with self._lock:
            if self._budget_stop_reason:
                return
            self._budget_stop_reason = str(exc) or "预算已耗尽"
            self.services.control.stop(self._budget_stop_reason)
            self.services.cancel.cancel(self._budget_stop_reason)
            self.store.emit(KIND_BUDGET_STOP, stage=node.stage, node_id=node.node_id,
                            scope_key=node.scope_key, message=self._budget_stop_reason)

    def _execute(self, node: Node, digest: str):
        try:
            self.services.cancel.checkpoint()
            self.services.control.check()
        except BudgetExceeded as exc:
            self._stop_for_budget(node, exc)
            raise
        except Cancelled:
            raise
        self.store.emit(KIND_STAGE_STARTED, stage=node.stage, node_id=node.node_id,
                        scope_key=node.scope_key)
        started = self.services.wall_clock()
        ctx = StageContext(node=node, request=self._request_obj, plan=self._plan_obj,
                           workspace=self.services.workspace, context=self.services.context,
                           services=self.services)
        impl = self.services.stages.get(node.stage)
        try:
            # Source formatting fans out by material inside its own stage.
            scope = (ExecutionScope(self.store.run_id) if node.stage == 'source_format'
                     and node.scope_key == 'book' else
                     ExecutionScope(self.store.run_id, node.scope_key, node.stage))
            with self.services.control.work_scope(scope):
                result = impl(ctx)
        except BudgetExceeded as exc:
            # Stop at the worker boundary, before the scheduler can dispatch
            # another pending node while waiting to collect this future.
            self._stop_for_budget(node, exc)
            raise
        except BaseException:
            # Gateway accounts real calls itself. A local unreserved failure did not spend.
            raise
        if not isinstance(result, StageResult):
            raise ContractError(
                f"阶段 {node.stage!r} 的实现没有返回 StageResult（返回了 "
                f"{type(result).__name__}）—— 阶段结果必须结构化，不能只回一个布尔值")
        result.started_at = result.started_at or started
        result.finish()

        with self._lock:
            state = NodeState(node_id=node.node_id, stage=node.stage, scope_key=node.scope_key,
                              execution_state=result.execution_state,
                              quality_state=result.quality_state,
                              attempt=self._states[node.node_id].attempt + 1 if node.node_id in self._states else 1,
                              inputs_digest=digest,
                              outputs=[o.as_dict() for o in result.outputs],
                              error=result.error, findings=list(result.findings),
                              usage_ref=result.usage_ref or "",
                              started_at=result.started_at, finished_at=result.finished_at)
            self._mark(node.node_id, node, state.execution_state, quality_state=state.quality_state,
                       inputs_digest=digest, outputs=state.outputs, error=state.error,
                       findings=state.findings, attempt=state.attempt,
                       usage_ref=state.usage_ref, started_at=state.started_at)
            # 记下阶段声明的"实际读过的文件"，resume 时靠它重新读盘校验
            self._record_declared_inputs(node, result)
        kind = {ExecutionState.SUCCEEDED: KIND_STAGE_FINISHED,
                ExecutionState.CACHED: KIND_STAGE_CACHED,
                ExecutionState.BLOCKED: KIND_STAGE_BLOCKED,
                ExecutionState.FAILED: KIND_STAGE_FAILED,
                ExecutionState.NOT_APPLICABLE: KIND_STAGE_FINISHED,
                ExecutionState.CANCELLED: KIND_STAGE_SKIPPED}[result.execution_state]
        self.store.emit(kind, stage=node.stage, node_id=node.node_id,
                        scope_key=node.scope_key,
                        message=(result.error or {}).get("reason", "")
                        or result.execution_state.value,
                        data={"quality_state": result.quality_state.value,
                              "duration": result.duration})
        return result, state

    def _load_request(self):
        from ..contracts.request import RunRequest
        return RunRequest.from_dict(_json.loads(self.store.request_path.read_text(encoding="utf-8")))


    def _publish_run_status(self, pending, in_flight, network_down):
        """修改计划 E3/E5（并入 G1）：运行状态写各通道实际在途数与等待原因（约每 2 秒一次）。"""
        now = time.monotonic()
        if now - getattr(self, '_last_run_status', 0.0) < 2.0:
            return
        self._last_run_status = now
        status_fn = getattr(self.services.control, 'channel_status', None)
        if not callable(status_fn):
            return
        waiting_dependencies = sum(1 for nid in pending if nid not in in_flight)
        snapshot = {**status_fn(), 'nodes': {'running': len(in_flight),
                    'waiting_for_dependencies': waiting_dependencies},
                    'network_wait': bool(network_down), 'at': time.time()}
        try:
            self.store.set_status(self.store.load_state().get('status') or 'running', run_status=snapshot)
        except Exception:                                    # noqa: BLE001
            pass  # Status telemetry never stops a run.

    def _body_acceptance(self, nodes, failed, blocked, incomplete):
        """修改计划（用户 2026-10-20）：只看正文——lesson 全部完成、各页浏览器检查没报正文显示问题。"""
        from ..core.jsonio import read_json_soft
        lessons = [n for n in self.graph.nodes if n.stage == 'lesson']
        renders = [n for n in self.graph.nodes if n.stage == 'render']
        if (not lessons or not renders
                or any(nodes[nid].stage in ('text_audit', 'figures') for nid in failed)):
            return False, []
        if any(not (self._states.get(n.node_id) and self._states[n.node_id].finished_ok()) for n in lessons + renders):
            return False, []
        notes = []
        for node in renders:
            receipt = read_json_soft(self.store.work / 'products' / 'render' / f'{node.scope_key}.json') or {}
            report = (receipt.get('payload') or {}).get('browser_report') or {}
            if report.get('status') == 'failed':
                return False, []                               # 页面正文显示有问题
            if report.get('status') == 'blocked':
                notes.append(f'{node.scope_key} 未能做浏览器核对')
        others = [nid for nid in (*failed, *blocked, *incomplete) if nodes[nid].stage not in ('lesson', 'render')]
        if others:
            notes.append(f'{len(others)} 个非正文阶段未完成（如 {others[:3]}）')
        needs = [s.node_id for s in self._states.values()
                 if s.finished_ok() and s.quality_state is not QualityState.ACCEPTED]
        if needs:
            notes.append(f'{len(needs)} 个阶段待复核或未核实')
        return True, notes

    def _load_plan(self):
        from ..contracts.scope import ScopePlan
        return ScopePlan.from_dict(_json.loads(self.store.plan_path.read_text(encoding="utf-8")))

    def _mark(self, node_id: str, node: Node, state: ExecutionState, *,
              quality_state: QualityState | None = None, inputs_digest: str = "",
              outputs=None, error=None, findings=None, attempt: int = 0,
              usage_ref: str = "", started_at: float | None = None) -> None:
        with self._lock:
            previous = self._states.get(node_id)
            record = NodeState(
                node_id=node_id, stage=node.stage, scope_key=node.scope_key,
                execution_state=state,
                quality_state=(quality_state if quality_state is not None
                               else (previous.quality_state if previous
                                     else QualityState.NOT_CHECKED)),
                attempt=attempt or (previous.attempt if previous else 1),
                inputs_digest=inputs_digest or (previous.inputs_digest if previous else ""),
                # 声明过的输入文件必须跟着状态走：丢了它们，"读过但不在输出清单里"
                # 的那些文件就又变回盲区（这正是本机制要治的病）。
                input_files=(previous.input_files if previous else ()),
                input_digests=(dict(previous.input_digests) if previous else {}),
                outputs=list(outputs or []),
                error=error, findings=list(findings or []),
                usage_ref=usage_ref, started_at=started_at,
                finished_at=self.services.wall_clock())
            self._states[node_id] = record
            self.store.update_node(record)

    # ── 收尾
    def _policy_identity(self) -> dict:
        """这次运行用的策略来源与摘要（进 `RunResult` → `final.json`，供验收与复现）。"""
        policy = getattr(self.services.control, "policy", None)
        if policy is None:
            return {"policy_source": "", "policy_digest": ""}
        try:
            digest = str(policy.digest())
        except Exception:                                     # noqa: BLE001
            digest = ""
        return {"policy_source": str(getattr(policy, "policy_source", "") or ""),
                "policy_digest": digest}

    def _finish(self, started: float) -> RunResult:
        counts: dict[str, int] = {}
        quality: dict[str, int] = {}
        failed: list[str] = []
        for node_id, state in self._states.items():
            counts[state.execution_state.value] = counts.get(state.execution_state.value, 0) + 1
            effective = state.quality_state.value
            quality[effective] = quality.get(effective, 0) + 1
            if state.execution_state is ExecutionState.FAILED:
                failed.append(node_id)

        blocked = {nid: (state.error or {}).get("reason", "阶段阻断")
                   for nid, state in self._states.items()
                   if state.execution_state is ExecutionState.BLOCKED}
        cancelled = bool(self._cancelled_nodes) or self.services.cancel.cancelled

        # 质量门：required 节点必须 succeeded/cached 且 accepted
        nodes = self.graph.by_id()
        not_accepted = [nid for nid, node in nodes.items()
                        if node.required and nid in self._states
                        and self._states[nid].quality_state is not QualityState.ACCEPTED
                        and self._states[nid].execution_state
                        is not ExecutionState.NOT_APPLICABLE]
        incomplete = [nid for nid in nodes if nid not in self._states]
        review = self._review_enabled
        if review:
            # Frozen generation/receipt checks do not decide substantive quality.
            # Missing actual text, media or page review remains unresolved.
            not_accepted = [nid for nid in not_accepted
                if nodes[nid].stage in ('text_audit', 'audit', 'render')
                or self._states[nid].quality_state in (QualityState.NEEDS_REVIEW, QualityState.REJECTED)]

        # Distinguish quality-gate propagation from an execution failure. Every
        # blocked descendant must trace to a completed but unaccepted upstream.
        quality_blocked = set()
        for node in self.graph.nodes:
            if node.node_id not in blocked:
                continue
            state = self._states[node.node_id]
            if str((state.error or {}).get("reason", "")).startswith("上游 ") and any(
                dep in quality_blocked or (
                    dep in self._states and
                    self._states[dep].execution_state in (ExecutionState.SUCCEEDED, ExecutionState.CACHED) and
                    self._states[dep].quality_state != QualityState.ACCEPTED and
                    dispatch_quality_gate(node.stage, nodes[dep].stage))
                for dep in node.requires):
                quality_blocked.add(node.node_id)

        preview_available = any(
            s.finished_ok() and any(o.get('kind') == 'render.html' and Path(o.get('path') or '').is_file()
                                    for o in s.outputs)
            for s in self._states.values() if s.stage == 'render')
        partial = preview_available and bool(failed or blocked or incomplete)
        # 用户 2026-10-20 定：按正文判定验收——全部正文已生成、页面正文能正常显示即算通过；
        # 媒体缺失、审核未核实等技术问题只在提示与运行记录里列出，不影响退出码。
        body_ok, body_notes = (self._body_acceptance(nodes, failed, blocked, incomplete)
                               if review and not cancelled and not self._budget_stop_reason else (False, []))
        if self._budget_stop_reason:
            status, exit_code = "budget_stopped", EXIT_BUDGET
        elif cancelled:
            status, exit_code = "cancelled", EXIT_CANCELLED
        elif body_ok:
            status, exit_code = "succeeded", EXIT_OK
        elif partial:
            status, exit_code = 'partial', EXIT_QUALITY
        elif failed or (set(blocked) - quality_blocked) or incomplete:
            status, exit_code = "failed", EXIT_USAGE
        elif (not_accepted or quality_blocked) and review:
            status, exit_code = "needs_review", EXIT_QUALITY
        else:
            status, exit_code = "succeeded", EXIT_OK

        scope_accepted = bool(body_ok)
        release_ready = False

        failure_stage = None
        for nid in (failed + list(blocked)):
            failure_stage = nodes[nid].stage if nid in nodes else failure_stage
            if failure_stage:
                break

        hint = ""
        gate = getattr(self.services.control, 'network_gate', None)
        network_paused = bool(gate is not None and gate.paused)
        if self._budget_stop_reason:
            hint = (f"预算停止：{self._budget_stop_reason}。已有产物保留；"
                    "恢复沿用原尝试记录与额度，不会重置预算。")
        elif network_paused:
            hint = (f"网络中断暂停：连续断网超过 {gate.pause_after / 3600:g} 小时，已安全停止；"
                    f"网络恢复后用 `aifs resume --run {self.store.run_id}` 继续，所有额度不变。")
        elif cancelled:
            hint = f"运行已取消。用 `aifs resume --run {self.store.run_id}` 从已完成处继续。"
        elif body_ok:
            hint = ('正文已全部生成，页面正文显示正常（按正文判定通过）。'
                    + ('其余记录在案的技术问题：' + '；'.join(body_notes) if body_notes else ''))
        elif partial:
            hint = '已生成可用部分的 HTML；缺失及自动处理未决对象保留在运行记录中，本次自动运行已结束。'
        elif failed:
            hint = f"有 {len(failed)} 个阶段失败：{failed[:3]}。修好输入或权限后 resume。"
        elif blocked:
            hint = f"有 {len(blocked)} 个节点因上游不满足被阻断（**没有**拿旧输出接着跑）。"
        elif incomplete:
            hint = f"有 {len(incomplete)} 个节点未开始：{incomplete[:3]}。"
        elif review:
            hint = ('本轮实质审核仍有未解决或未核实问题；保留已有产物和问题记录。'
                    if not_accepted else '本轮实质审核已完成。')
        else:
            hint = "执行已完成；实质审核已关闭。"

        result = RunResult(
            run_id=self.store.run_id, book_id=self.services.context.book_id,
            goal=self.graph.goal, profile=self.graph.profile, status=status,
            exit_code=exit_code, scope_accepted=scope_accepted,
            release_ready=release_ready, execution_counts=counts, quality_counts=quality,
            quality_overrides={},
            preview_available=preview_available, partial=partial,
            failed_nodes=failed, blocked_nodes=blocked, truncated_at=self.graph.truncated_at,
            failure_stage=failure_stage, recovery_hint=hint,
            review_enabled=self._review_enabled,
            review_status=(('needs_review' if not_accepted or failed or blocked or incomplete else
                            'passed' if any(n.stage in ('text_audit','audit','render')
                                and nid in self._states for nid,n in nodes.items()) else 'not_run')
                           if review else 'not_run'),
            elapsed_seconds=self.services.wall_clock() - started,
            **self._policy_identity())
        self.store.set_status(status, exit_code=exit_code, release_ready=release_ready,
                              scope_accepted=scope_accepted, failure_stage=failure_stage,
                              quality_overrides={},
                              preview_available=preview_available, partial=partial,
                              stop_reason=(self._budget_stop_reason or
                                           (NETWORK_PAUSE_REASON if network_paused
                                            else self.services.control.stop_reason)),
                              execution=self.services.control.snapshot())
        self.store.emit(KIND_RUN_FINISHED, message=status,
                        data={"exit_code": exit_code, "release_ready": release_ready,
                              "execution_counts": counts, "quality_counts": quality})
        return result



__all__ = ["STAGE_VERSION", "RunResult", "Runner"]
