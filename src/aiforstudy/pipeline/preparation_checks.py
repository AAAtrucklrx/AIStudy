"""Declared preparation inputs and validation of the assembled catalog."""
from pathlib import Path

from ..blocks.parse.catalog import build_catalog, verify_references
from ..core.identity import KEY_RE
from ..core.jsonio import read_json_soft
from ..errors import CapabilityError
from ..providers import mineru
from ..core.digest import digest_file
from .services import StageContext

# Dependencies belong to the consumer, never to the entire mutable parse tree.
# Include absent optional files so their later appearance invalidates that proof.
CATALOG_INPUTS = ('toc.v2.json', 'body.json', 'chapters.json', 'toc.draft.json',
    'toc.review.json', 'toc.dual-source.json', 'toc.authority.json', 'toc.decisions.json',
    'toc.json', 'toc.pdf.json', 'toc.visual.json', 'toc.comparison.json',
    'toc.arbitration.json', 'toc.alignment.json', 'toc.regions.json', 'pdf.path', 'ingest.json')


def parse_input_files(ctx, *names, unit_sources=False):
    root = Path(ctx.context.parse)
    paths = [str(root / name) for name in names]
    if unit_sources:
        catalog = read_json_soft(root / 'chapters.json') or {}
        paths.extend(str(root / row['original_text']) for row in catalog.get('lesson_units', [])
                     if isinstance(row, dict) and row.get('original_text'))
    return tuple(dict.fromkeys(paths))


def source_material_input_files(ctx):
    """Only original-source and directory inputs affect read-only materials."""
    from ..core.source_materials import INPUTS
    from ..core.course_library import library_input_files
    return (*parse_input_files(ctx, 'source_materials.json', *INPUTS),
            *(str(p) for p in library_input_files(Path(ctx.context.parse) / 'course-library')))


def catalog_input_files(ctx):
    return (*parse_input_files(ctx, *CATALOG_INPUTS), *source_material_input_files(ctx))


def _declared_source_hash(ctx: StageContext) -> tuple[str, str]:
    """本次认定的源哈希与它的出处。

    可读取的注册 PDF 必须现算字节指纹，并与注册表冻结身份核对；不能由旧声明覆盖
    实际文件。文件不在本地时才保留注册表声明供只读导入检查；两者都没有则返回空串。
    """
    for source in ctx.context.sources:
        if source.kind == "pdf" and Path(source.path).is_file():
            actual = digest_file(source.path)
            if (source.sha256 and str(source.sha256).strip().lower().removeprefix('sha256:')
                    != actual.removeprefix('sha256:')):
                raise CapabilityError('PDF 内容指纹与注册表冻结指纹不一致；不得复用旧 MinerU 产物')
            return actual, "local-file"
    for source in ctx.context.sources:
        if source.kind == "pdf" and source.sha256:
            return str(source.sha256), "registry"
    return "", "absent"


def _verify_local_mineru(parse_root: Path) -> dict:
    """核验"要复用的那份 MinerU 产物"确实还是 `ingest.json` 记的那一份。

    为什么值得单独一步：`decide()` 回答的是"目录里有产物"，不回答"盘上这份还是当初那份"。
    `ingest.json` 里恰好记着 `mineru.layout_sha256`（真实书写着它），拿它跟盘上重算的比一次，
    就把"看起来没问题的复用"变成了"核验过的复用"。对不上就阻断 —— 而不是"凑合用"。
    """
    present, mineru_dir = mineru.local_result_present(parse_root)
    if not present:
        return {"ok": False, "reason": f"没有可复用的 MinerU 产物：{mineru_dir}"}
    ingest = read_json_soft(Path(parse_root) / "ingest.json") or {}
    recorded = ""
    if isinstance(ingest.get("mineru"), dict):
        recorded = str(ingest["mineru"].get("layout_sha256") or "")
    files = []
    layout_sha = ""
    for marker in mineru.LAYOUT_MARKERS:
        path = Path(mineru_dir) / marker
        if not path.is_file():
            continue
        token = digest_file(path)
        files.append({"file": marker, "sha256": token})
        if marker == "layout.json":
            layout_sha = token
    if recorded and layout_sha and layout_sha.removeprefix("sha256:") != recorded:
        return {"ok": False, "files": files, "recorded_layout_sha256": recorded,
                "reason": (f"要复用的 MinerU 产物指纹与 ingest.json 记的不一致："
                           f"{layout_sha.removeprefix('sha256:')} ≠ {recorded}。"
                           f"方案 §11：**文件存在不是缓存有效证据**，所以这里阻断而不是沿用。")}
    return {"ok": True, "files": files, "recorded_layout_sha256": recorded,
            "layout_sha256": layout_sha}


def check_catalog(ctx):
    parse = Path(ctx.context.parse)
    catalog, details = build_catalog(parse, book_id=ctx.context.book_id,
                                     revision=ctx.context.revision)
    verify = details['verify']
    reconciliation = details['reconciliation']
    materials = read_json_soft(parse / 'source_materials.json') or {}
    references = verify_references(ctx.context.lessons, catalog)
    blocked = sorted({key for ambiguity in catalog.ambiguities
                      for key in (*ambiguity.candidates, ambiguity.subject)
                      if isinstance(key, str) and KEY_RE.match(key)})
    payload = {**catalog.as_dict(), 'blocked_units': blocked,
               'reconciliation': reconciliation, 'references': references,
               'source_materials': {'source_dir': str(parse.resolve()),
                                    'count': len(materials.get('materials', []))}}
    errors = [*verify['problems'], *(row['why'] for row in reconciliation['unmatched'])]
    pending = [{'code': 'needs-review', **row.as_dict()} for row in catalog.needs_review
               if not row.resolved]
    findings = [*pending, *({'code': 'reference-missing', **row} for row in references['missing']),
                *({'code': 'ambiguity', **row.as_dict()} for row in catalog.ambiguities),
                *({'code': 'catalog-problem', 'why': why} for why in errors)]
    return payload, findings, errors, bool(pending or blocked)
