"""Shared artifact IO and explicitly allowed runtime adapters for the current graph."""
from __future__ import annotations
from pathlib import Path
import sys
from ..contracts.artifact import ArtifactRef
from ..core.digest import digest_of
from ..core.jsonio import read_json_soft,write_json_atomic
from ..errors import ContractError
from .services import StageContext
from .graph import GRAPH_VERSION
SHELL_VERSION = GRAPH_VERSION
PRODUCTS_DIR = "products"

def _store_root(ctx: StageContext) -> Path:
    from .work_paths import store_root
    return store_root(getattr(ctx,'workspace',None),ctx.services.store)


def _product_path(ctx: StageContext, name: str) -> Path:
    node_part = ctx.node.node_id.replace("/", "_")
    stem = node_part if name == ctx.node.stage else f"{node_part}.{name}"
    return _store_root(ctx) / PRODUCTS_DIR / name / f"{stem}.json"


def _inputs_fingerprint(inputs: dict) -> str:
    """输入的逻辑指纹。调用方必须只放**内容哈希与逻辑身份**（§11）。"""
    return digest_of(inputs)


def _emit(ctx: StageContext, *, name: str, kind: str, file_type: str, payload: dict,
          inputs: dict, findings: list[dict] | None = None,
          path: Path | None = None) -> ArtifactRef:
    """写一份带 `_meta` 与内容指纹的产物，并返回它的带版本引用。

    `path` 只给**单元粒度的壳**用：它们的产物必须能被下游按"阶段 + 单元键"找到
    （`audit` 要读 `lesson` 那一份），所以不能用 `node_id` 拼路径 —— 那会让
    `lesson:CH01-S01` 与 `audit:CH01-S01` 各自算出不同的文件名，谁也读不到谁。
    """
    fingerprint = _inputs_fingerprint(inputs)
    path = Path(path) if path is not None else _product_path(ctx, name)
    write_json_atomic(path, {
        "_meta": {
            "file_type": file_type,
            "schema_version": "1.0",
            "generator": "aiforstudy.pipeline.stage_io",
            "shell_version": SHELL_VERSION,
            "note": "正式流水线内部适配产物；执行状态、内容核实与展示状态分别记录",
            "book_id": ctx.context.book_id,
            "revision": ctx.context.revision,
            "stage": ctx.node.stage,
            "node_id": ctx.node.node_id,
            "scope_key": ctx.node.scope_key,
            "run_id": str(getattr(ctx.services.store, "run_id", "") or ""),
            # 逻辑输入指纹：不含 run_id/时间/绝对路径，可跨机器比较
            "inputs_fingerprint": fingerprint,
            "field_notes": {
                "inputs_fingerprint": "这份产物吃的是哪些输入（内容哈希 + 逻辑身份）",
            },
        },
        "payload": payload,
        "findings": list(findings or []),
    })
    ref = ArtifactRef(book_id=ctx.context.book_id, kind=kind,
                      logical_key=f"{ctx.node.stage}:{ctx.node.scope_key}/{name}",
                      path=path, producer_stage=ctx.node.stage,
                      producer_version=SHELL_VERSION,
                      dependency_digest=fingerprint,
                      meta={"inputs_fingerprint": fingerprint, "shell": SHELL_VERSION})
    return ref.with_content()


def _repo_root() -> Path:
    """旧树（`blocks/`、`lib/`）所在的仓库根。

    正式流水线的内容适配仍复用这些实现。源码运行时取仓库目录，wheel 安装时
    优先取随包携带的 `_legacy_tree`；路径解析集中在这里，避免误读数据工作区的旧代码。
    retire_manifest 退休的是外部旧入口，不是当前正式链路需要的内部适配。
    """
    bundled = Path(__file__).resolve().parents[1] / '_legacy_tree'
    if (bundled / 'blocks').is_dir() and (bundled / 'lib').is_dir():
        return bundled
    return Path(__file__).resolve().parents[3]


def _unit_definition(ctx: StageContext, unit_id: str) -> dict | None:
    """从 `chapters.json` 取这个单元的定义。

    为什么从产物读而不是自己拼一个 dict：旧实现要的 `original_text` / `anchor` / `title`
    是**身份**，多处拼一份必然会漂移；`chapters.json` 是唯一的权威来源。
    """
    chapters = read_json_soft(Path(ctx.context.parse) / "chapters.json") or {}
    for unit in chapters.get("lesson_units") or []:
        if isinstance(unit, dict) and str(unit.get("unit_id")) == unit_id:
            return unit
    return None


# The loader is a whitelist, not a route to retired authors or validators.
_ADAPTER_MODULES = {
    "build": "blocks.render.build",
    "model_generate": "blocks.model.model_generate",
}
_ADAPTERS = {}

def _legacy(name: str):
    if name not in _ADAPTER_MODULES and not name.startswith("blocks.parse."):
        raise ContractError("retired or unsupported adapter: " + name)
    if name not in _ADAPTERS:
        import importlib
        root = _repo_root()
        for rel in ("", "lib", "blocks/model"):
            entry = str(root / rel)
            if entry not in sys.path:
                sys.path.insert(0, entry)
        _ADAPTERS[name] = importlib.import_module(_ADAPTER_MODULES.get(name,name))
    return _ADAPTERS[name]


def _gateway_client(ctx, *, role, bucket):
    from .gateway_client import _gateway_client as client
    return client(ctx, role=role, bucket=bucket)
