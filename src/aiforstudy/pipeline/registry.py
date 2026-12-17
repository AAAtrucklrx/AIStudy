"""Stage implementations for the current execution graph."""
from ..errors import ContractError
from .graph import CANONICAL_STAGES, GRAPH_VERSION
from .services import StageRegistry


def release_registry(*, graph_version=GRAPH_VERSION):
    if graph_version != GRAPH_VERSION:
        raise ContractError(f"图版本 {graph_version} 只读；请用 {GRAPH_VERSION} 新建运行")
    from .content_stages import lesson_stage
    from .chapter_summary import chapter_summary_stage
    from .delivery_stage import build_stage
    from .media_stages import interaction_stage, media_stage
    from .preparation import parse_stage, prepare_stage

    implementations = {'parse': parse_stage, 'prepare': prepare_stage, 'lesson': lesson_stage,
                       'chapter_summary': chapter_summary_stage,
                       'media': media_stage, 'interaction': interaction_stage, 'build': build_stage}
    if implementations.keys() != {spec.name for spec in CANONICAL_STAGES}:
        raise ContractError('阶段实现与阶段图不一致')
    registry = StageRegistry(implementations)
    registry.graph_version = GRAPH_VERSION
    return registry
