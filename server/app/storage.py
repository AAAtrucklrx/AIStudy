"""Safe streaming file storage and ZIP package validation."""
from __future__ import annotations

import hashlib
import os
import re
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from .config import Settings

#: Matches desktop/src/catalog.ts `id()` validation exactly.
IDENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,95}$", re.IGNORECASE)
FILENAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,160}$")
ALLOWED_PLATFORMS = frozenset({"linux-appimage", "linux-deb", "win-nsis", "win-x64", "macos-arm64", "macos-x64"})
ALLOWED_RELEASE_EXTS = frozenset({".appimage", ".deb", ".exe", ".msi", ".dmg", ".zip", ".tar.gz"})
CHUNK_BYTES = 1024 * 1024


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
    if not IDENT_RE.match(cleaned):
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
    if not FILENAME_RE.match(name):
        raise StorageError("安装包文件名包含非法字符。")
    lower = name.lower()
    if not any(lower.endswith(ext) for ext in ALLOWED_RELEASE_EXTS):
        raise StorageError("不支持的安装包扩展名。")
    return name


def validate_book_zip(zip_path: Path) -> None:
    """Verify the uploaded book/chapter ZIP is valid, safe, and contains reader entry files."""
    if not zipfile.is_zipfile(zip_path):
        raise StorageError("上传文件不是有效的 ZIP 压缩包。")
    has_index = False
    has_data_js = False
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if not infos:
            raise StorageError("ZIP 压缩包为空。")
        for info in infos:
            norm = info.filename.replace("\\", "/")
            if norm.startswith("/") or ".." in Path(norm).parts:
                raise StorageError(f"ZIP 内包含不安全路径：{info.filename}")
            if norm.endswith("/index.html") or norm == "index.html":
                has_index = True
            if norm.endswith("/data/data.js") or norm == "data/data.js":
                has_data_js = True
    if not (has_index and has_data_js):
        raise StorageError("教材 ZIP 缺少必要入口文件（需包含 index.html 与 data/data.js）。")


def ensure_within(root: Path, candidate: Path) -> Path:
    resolved_root = root.resolve()
    resolved = candidate.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise StorageError("非法文件路径。") from exc
    return resolved


async def save_upload_stream(
    upload: UploadFile,
    *,
    settings: Settings,
    target_relpath: str,
    max_bytes: int,
    validate_zip: bool = False,
) -> StoredFile:
    settings.tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = settings.tmp_dir / f"upload-{uuid.uuid4().hex}.tmp"
    dest_path = ensure_within(settings.data_dir, settings.data_dir / target_relpath)
    hasher = hashlib.sha256()
    total = 0
    try:
        with tmp_path.open("wb") as fh:
            while True:
                chunk = await upload.read(CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise StorageError(f"文件超出最大限制（{max_bytes // (1024 * 1024)} MB）。")
                hasher.update(chunk)
                fh.write(chunk)
        if total == 0:
            raise StorageError("上传文件为空。")
        if validate_zip:
            validate_book_zip(tmp_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp_path, dest_path)
        os.chmod(dest_path, 0o644)
        return StoredFile(
            relpath=target_relpath.replace("\\", "/"),
            abs_path=dest_path,
            sha256=hasher.hexdigest(),
            size_bytes=total,
        )
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def remove_stored_file(settings: Settings, relpath: str | None) -> None:
    if not relpath:
        return
    try:
        target = ensure_within(settings.data_dir, settings.data_dir / relpath)
    except StorageError:
        return
    if target.is_file():
        target.unlink(missing_ok=True)
