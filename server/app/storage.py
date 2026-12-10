"""Safe streaming file storage and ZIP package validation."""
from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import stat
import struct
import tempfile
import uuid
import zipfile
import zlib
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from threading import RLock
from typing import BinaryIO, Iterator

from fastapi import UploadFile

from .config import Settings

#: Matches desktop/src/catalog.ts `id()` validation exactly.
IDENT_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,95}", re.IGNORECASE | re.ASCII)
FILENAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,160}$")
ALLOWED_PLATFORMS = frozenset({"linux-appimage", "linux-deb", "win-nsis", "win-x64", "macos-arm64", "macos-x64"})
ALLOWED_RELEASE_EXTS = frozenset({".appimage", ".deb", ".exe", ".msi", ".dmg", ".zip", ".tar.gz"})
STATIC_EXTENSIONS = frozenset({
    ".html", ".htm", ".css", ".js", ".mjs", ".json", ".txt", ".md", ".vtt", ".pdf",
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".ico",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp4", ".m4a", ".mp3", ".wav",
    ".ogg", ".webm", ".map",
})
UNSAFE_COMPONENT = re.compile(r'[\\:*?"<>|\x00-\x1f\x7f]')
PUBLICATION_LOCK = RLock()  # The production service uses one worker.
CHUNK_BYTES = 1024 * 1024
MAX_ZIP_INDEX_BYTES = 12 * 1024 * 1024


class StorageError(ValueError):
    """Raised when an upload violates format, size, or safety constraints."""


@dataclass(frozen=True)
class StoredFile:
    relpath: str
    abs_path: Path
    sha256: str
    size_bytes: int


def validate_ident(value: str, label: str) -> str:
    cleaned = value.strip()
    if not IDENT_RE.fullmatch(cleaned):
        raise StorageError(f"{label} 格式无效，仅允许字母、数字、点、下划线和短横线，且以字母或数字开头。")
    return cleaned


def validate_platform(value: str) -> str:
    cleaned = value.strip().lower()
    if cleaned not in ALLOWED_PLATFORMS:
        allowed = ", ".join(sorted(ALLOWED_PLATFORMS))
        raise StorageError(f"不支持的平台标识 {value!r}，可选值：{allowed}")
    return cleaned


def validate_release_filename(filename: str) -> str:
    name = Path(filename or "").name.strip()
    if not FILENAME_RE.fullmatch(name):
        raise StorageError("安装包文件名包含非法字符。")
    lower = name.lower()
    if not any(lower.endswith(ext) for ext in ALLOWED_RELEASE_EXTS):
        raise StorageError("不支持的安装包扩展名。")
    return name


def ensure_within(root: Path, candidate: Path) -> Path:
    resolved_root = root.resolve()
    resolved = candidate.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise StorageError("非法文件路径。") from exc
    return resolved


def _check_zip_directory(source: BinaryIO, max_files: int) -> None:
    """Bound the work of ZipFile, which reads its entire directory into memory.

    Reuse CPython's bounded EOCD/ZIP64 tail parser, then count actual records
    without allocating ZipInfo objects or trusting the footer's member count.
    """
    try:
        end = zipfile._EndRecData(source)
    except (OSError, struct.error) as exc:
        raise StorageError("教材 ZIP 目录无效。") from exc
    if end is None:
        raise StorageError("教材 ZIP 缺少完整目录。")
    size = end[zipfile._ECD_SIZE]
    offset = end[zipfile._ECD_OFFSET]
    gap = end[zipfile._ECD_LOCATION] - size - offset
    # CPython versions report either the ZIP64 EOCD or the legacy EOCD location.
    zip64_records = zipfile.sizeEndCentDir64 + zipfile.sizeEndCentDir64Locator
    if gap != 0 and not (end[zipfile._ECD_SIGNATURE] == zipfile.stringEndArchive64 and gap == zip64_records):
        raise StorageError("教材 ZIP 目录偏移无效。")
    if size > MAX_ZIP_INDEX_BYTES or end[zipfile._ECD_ENTRIES_TOTAL] > max_files:
        raise StorageError("教材 ZIP 的文件目录超出上限。")
    source.seek(offset)
    stop = offset + size
    count = 0
    while source.tell() < stop:
        header = source.read(zipfile.sizeCentralDir)
        if len(header) != zipfile.sizeCentralDir or not header.startswith(zipfile.stringCentralDir):
            raise StorageError("教材 ZIP 的文件目录损坏。")
        count += 1
        if count > max_files:
            raise StorageError("教材 ZIP 的文件数量超出上限。")
        name, extra, comment = struct.unpack_from("<HHH", header, 28)
        source.seek(name + extra + comment, os.SEEK_CUR)
    if source.tell() != stop or count != end[zipfile._ECD_ENTRIES_TOTAL]:
        raise StorageError("教材 ZIP 的文件目录不完整。")


def _zip_readers(zf: zipfile.ZipFile, cfg: Settings, chapter_id: str) -> dict[PurePosixPath, str]:
    """Inspect all member metadata before creating any files."""
    infos = zf.infolist()
    if len(infos) > cfg.max_preview_files:
        raise StorageError("教材 ZIP 的文件数量超出上限。")
    if sum(info.file_size for info in infos) > cfg.max_preview_bytes:
        raise StorageError("教材 ZIP 解压后的大小超出上限。")
    seen = set()
    files = set()
    for info in infos:
        name = info.orig_filename.removesuffix("/")
        parts = name.split("/")
        if (len(parts) > 64 or len(name.encode("utf-8")) > 2048
                or any(not part or part.startswith(".") or part.endswith((" ", "."))
                       or UNSAFE_COMPONENT.search(part) or len(part.encode("utf-8")) > 255 for part in parts)):
            raise StorageError(f"ZIP 内包含不安全路径：{name!r}")
        key = name.casefold()
        if key in seen:
            raise StorageError(f"ZIP 内包含重复路径：{name}")
        seen.add(key)
        kind = stat.S_IFMT(info.external_attr >> 16)
        if kind not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG):
            raise StorageError("ZIP 内不允许符号链接或特殊文件。")
        if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise StorageError("教材 ZIP 需要使用未加密的存储或 Deflate 压缩。")
        if not info.is_dir():
            path = PurePosixPath(name)
            if path.suffix.lower() not in STATIC_EXTENSIONS:
                raise StorageError(f"不支持的静态预览文件：{name}")
            files.add(path)

    roots = sorted(p.parent for p in files if p.name == "index.html" and p.parent / "data/data.js" in files)
    if not roots:
        raise StorageError("教材 ZIP 的同一入口下需包含 index.html 与 data/data.js。")
    if chapter_id and len(roots) != 1:
        raise StorageError("单章 ZIP 应仅包含一个阅读入口。")
    readers: dict[PurePosixPath, str] = {}
    entry_ids = set()
    for root in roots:
        if any(parent in readers for parent in root.parents):
            raise StorageError("教材 ZIP 不支持嵌套的阅读入口。")
        entry = chapter_id or root.name or "all"
        if len(roots) == 1 and not IDENT_RE.fullmatch(entry):
            entry = "all"
        validate_ident(entry, "阅读入口")
        if entry.casefold() in entry_ids:
            raise StorageError("教材 ZIP 中的阅读入口重名。")
        entry_ids.add(entry.casefold())
        readers[root] = entry
    return readers


def _unpack_preview(source: BinaryIO, stage: Path, cfg: Settings, chapter_id: str) -> None:
    written = 0
    try:
        _check_zip_directory(source, cfg.max_preview_files)
        with zipfile.ZipFile(source) as zf:
            readers = _zip_readers(zf, cfg, chapter_id)
            for info in zf.infolist():
                if info.is_dir():
                    continue
                path = PurePosixPath(info.filename)
                root = next((p for p in path.parents if p in readers), None)
                if root is None:
                    continue
                target = ensure_within(stage, stage / readers[root] / path.relative_to(root))
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as member, target.open("xb") as output:
                    while chunk := member.read(CHUNK_BYTES):
                        written += len(chunk)
                        if written > cfg.max_preview_bytes:
                            raise StorageError("教材 ZIP 解压后的大小超出上限。")
                        output.write(chunk)
                target.chmod(0o644)
    except (zipfile.BadZipFile, EOFError, zlib.error, FileExistsError, NotADirectoryError,
            IsADirectoryError, UnicodeError) as exc:
        raise StorageError("教材 ZIP 损坏或包含冲突的路径。") from exc


def _preview_location(cfg: Settings, relpath: str, sha256: str) -> tuple[Path, Path, str]:
    parts = PurePosixPath(relpath).parts
    if (len(parts) != 4 or parts[0] != "packages" or not parts[3].endswith(".zip")
            or not re.fullmatch(r"[a-f0-9]{64}", sha256)):
        raise StorageError("教材包身份无效。")
    book, version, package = (validate_ident(value, "教材包标识")
                              for value in (parts[1], parts[2], parts[3][:-4]))
    generation = cfg.data_dir / "preview-generations" / book / version / package / sha256
    aliases = cfg.data_dir / "preview" / book / version
    return generation, aliases, package


def _install_preview(cfg: Settings, source: BinaryIO, generation: Path, package: str) -> None:
    cfg.tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cfg.tmp_dir, prefix="preview-") as tmp:
        stage = Path(tmp) / "readers"
        stage.mkdir(mode=0o755)
        _unpack_preview(source, stage, cfg, "" if package == "all" else package)
        generation.parent.mkdir(parents=True, exist_ok=True)
        try:
            stage.rename(generation)
        except OSError as exc:
            # Two workers can finish the same verified generation concurrently.
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not generation.is_dir():
                raise


def _set_alias(link: Path, target: str | None) -> None:
    if target is None:
        link.unlink(missing_ok=True)
        return
    temporary = link.with_name(f".entry-{uuid.uuid4().hex}")
    try:
        temporary.symlink_to(target, target_is_directory=True)
        temporary.replace(link)
    finally:
        temporary.unlink(missing_ok=True)


def _link_entries(generation: Path, aliases: Path, package: str, rollback: ExitStack | None = None) -> None:
    # Only server-created symlinks exist here. Record their original targets
    # so partial installation and metadata write failures restore the old layout.
    def change(link: Path, target: str | None) -> None:
        old = os.readlink(link) if link.is_symlink() else None
        if target != old:
            _set_alias(link, target)
            if rollback is not None:
                rollback.callback(_set_alias, link, old)

    aliases.mkdir(parents=True, exist_ok=True)
    for target in generation.iterdir():
        link = aliases / target.name
        if package == "all" and link.is_symlink() and link.resolve().parent.parent.name != "all":
            continue  # A separately published chapter wins over its archive copy.
        change(link, os.path.relpath(target, aliases))
    if package == "all":
        for link in aliases.iterdir():
            if link.name.startswith(".") or not link.is_symlink():
                continue
            target = link.resolve()
            if target.parent.parent == generation.parent and target.parent != generation:
                change(link, None)


def preview_entries(
    settings: Settings, package_relpath: str, sha256: str, *, prepare: bool = True,
) -> dict[str, Path] | None:
    """Locate verified readers; backfill a pre-upgrade ZIP once on its first read."""
    generation, aliases, package = _preview_location(settings, package_relpath, sha256)
    if not generation.is_dir():
        path = ensure_within(settings.data_dir, settings.data_dir / package_relpath)
        if not prepare:
            # None means a legacy package is present and awaits its first reader.
            return None if path.is_file() else {}
        with PUBLICATION_LOCK:
            if not generation.is_dir():
                try:
                    with path.open("rb") as source:
                        digest = hashlib.sha256()
                        while chunk := source.read(CHUNK_BYTES):
                            digest.update(chunk)
                        if digest.hexdigest() != sha256:
                            raise StorageError("存储的教材 ZIP 与登记的 SHA-256 不符。")
                        source.seek(0)
                        _install_preview(settings, source, generation, package)
                except FileNotFoundError as exc:
                    raise StorageError("教材 ZIP 文件不存在。") from exc
                _link_entries(generation, aliases, package)
    return {entry.name: entry for entry in sorted(generation.iterdir()) if entry.is_dir()}


def remove_book_previews(settings: Settings, book_id: str) -> None:
    book = validate_ident(book_id, "教材标识")
    for tree in ("preview", "preview-generations"):
        path = settings.data_dir / tree / book
        if path.is_dir():
            shutil.rmtree(path)


def remove_chapter_previews(settings: Settings, book_id: str, chapter_id: str, version: str) -> None:
    book = validate_ident(book_id, "教材标识")
    chapter = validate_ident(chapter_id, "章节标识")
    edition = validate_ident(version, "版本号")
    alias = settings.data_dir / "preview" / book / edition / chapter
    if alias.is_symlink():
        alias.unlink(missing_ok=True)
    generations = settings.data_dir / "preview-generations" / book / edition
    for target in [generations / chapter, *(generations / "all").glob(f"*/{chapter}")]:
        if target.is_dir():
            shutil.rmtree(target)


@contextmanager
def publish_upload(
    upload: UploadFile,
    *,
    settings: Settings,
    target_relpath: str,
    max_bytes: int,
    validate_zip: bool = False,
) -> Iterator[StoredFile]:
    """Install a spooled upload and commit its files only if the caller commits its metadata."""
    settings.tmp_dir.mkdir(parents=True, exist_ok=True)
    destination = ensure_within(settings.data_dir, settings.data_dir / target_relpath)
    digest = hashlib.sha256()
    size = 0
    with tempfile.TemporaryDirectory(dir=settings.tmp_dir, prefix="upload-") as tmp:
        staged = Path(tmp) / "staged"
        with staged.open("wb") as output:
            while chunk := upload.file.read(CHUNK_BYTES):
                size += len(chunk)
                if size > max_bytes:
                    raise StorageError(f"文件超出最大限制（{max_bytes // (1024 * 1024)} MB）。")
                digest.update(chunk)
                output.write(chunk)
        if not size:
            raise StorageError("上传文件为空。")
        staged.chmod(0o644)
        sha256 = digest.hexdigest()
        with PUBLICATION_LOCK, ExitStack() as rollback:
            if validate_zip:
                generation, aliases, package = _preview_location(settings, target_relpath, sha256)
                if not generation.is_dir():
                    with staged.open("rb") as source:
                        _install_preview(settings, source, generation, package)
                    rollback.callback(shutil.rmtree, generation)
                _link_entries(generation, aliases, package, rollback)

            destination.parent.mkdir(parents=True, exist_ok=True)
            backup = Path(tmp) / "previous"
            if destination.is_file():
                os.link(destination, backup)
            os.replace(staged, destination)
            if backup.exists():
                rollback.callback(os.replace, backup, destination)
            else:
                rollback.callback(destination.unlink, missing_ok=True)
            yield StoredFile(target_relpath, destination, sha256, size)
            rollback.pop_all()


def remove_stored_file(settings: Settings, relpath: str | None) -> None:
    if not relpath:
        return
    try:
        target = ensure_within(settings.data_dir, settings.data_dir / relpath)
    except StorageError:
        return
    if target.is_file():
        target.unlink(missing_ok=True)
