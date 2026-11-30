"""Animation runtime identity for media cache reuse."""
from ..errors import CapabilityError
from .services import BoundaryCancellation


def _animation_runtime_identity(ctx):
    """Shared animation/code-media probe before reuse, using actual services."""
    from ..blocks.visual.manim_adapter import default_services,limits_for_profile
    from ..blocks.visual.worker import probe_isolation,environment_hash
    from ..blocks.media.dependencies import file_identity
    import shutil
    services=default_services(workspace_root=ctx.workspace.root)
    probe=probe_isolation(services=services.worker_services(),
        limits=limits_for_profile(services.worker_dir,'draft'),collect_environment=True,
        cancel=BoundaryCancellation(getattr(ctx.services,'cancel',None),getattr(ctx.services,'control',None)))
    isolation=probe.get('isolation') or {}
    if not isolation.get('safe'):
        raise CapabilityError('动画当前隔离探针未通过，不能复用历史资源')
    typography=(probe.get('environment') or {}).get('math_tex') or {}
    if not typography.get('ok') or not typography.get('frame_hash'):
        raise CapabilityError('动画分数/上下标/中文混排实帧预检未通过：'+str(typography.get('detail')))
    return {'environment':environment_hash(probe,profile='draft'),
            'interpreter':file_identity(services.interpreter),
            'ffmpeg':file_identity(services.ffmpeg),'ffprobe':file_identity(shutil.which('ffprobe'))}
