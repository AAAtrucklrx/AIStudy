#!/usr/bin/env python3
"""Local CLI for packaging and publishing books or desktop releases to Starry."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

CHUNK_BYTES = 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
DATA_ASSIGNMENT = re.compile(r"(?:\s|/\*.*?\*/|//[^\n]*)*window\.__DATA__\s*=\s*", re.DOTALL)


def identifier(value: str, label: str) -> str:
    if not IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label}标识无效：{value!r}")
    return value


def parse_metadata(raw: bytes) -> dict:
    text = raw.decode("utf-8-sig")
    start = DATA_ASSIGNMENT.match(text)
    if not start:
        raise ValueError("data/data.js 缺少 window.__DATA__ JSON 赋值")
    payload = json.loads(text[start.end():].strip().removesuffix(";"))
    if not isinstance(payload, dict):
        raise ValueError("data/data.js 的教材数据必须是 JSON 对象")
    return payload


def read_metadata(source: Path) -> dict:
    if source.is_dir():
        return parse_metadata((source / "data/data.js").read_bytes())
    with zipfile.ZipFile(source) as archive:
        names = set(archive.namelist())
        for name in sorted(names):
            if name == "data/data.js" or name.endswith("/data/data.js"):
                if name.removesuffix("data/data.js") + "index.html" in names:
                    return parse_metadata(archive.read(name))
    raise ValueError(f"ZIP 缺少阅读器入口：{source}")


def book_title(data: dict) -> str:
    for key in ("display_title", "book_title", "book"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise ValueError("data/data.js 中找不到教材书名，请指定 --title")


def chapter_metadata(data: dict, directory: str, chapter_id: str = "") -> tuple[str, str]:
    roots = [item for item in data.get("tree", []) if isinstance(item, dict)]
    if not chapter_id and len(roots) == 1:
        chapter_id = roots[0].get("id", "")
    entry = identifier(chapter_id or directory, "章节")
    if entry.casefold() == "all":
        raise ValueError("章节标识 all 已保留给整书")
    pending = list(roots)
    row = None
    while pending:
        node = pending.pop()
        if node.get("id") == entry:
            row = node
            break
        pending.extend(child for child in node.get("children", []) if isinstance(child, dict))
    if row is None and len(roots) == 1:
        row = roots[0]
    title = (row or {}).get("title")
    return entry, title.strip() if isinstance(title, str) and title.strip() else entry


@dataclass
class Publication:
    sources: list[tuple[Path, str]]
    title: str
    chapter_id: str = ""
    chapter_title: str = ""
    sort_order: int = 0

    @property
    def filename(self) -> str:
        return f"{self.chapter_id or 'all'}.zip"


def check_reader(directory: Path) -> None:
    for relative in ("index.html", "data/data.js"):
        path = directory / relative
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"阅读器缺少普通文件 {path}")


@contextmanager
def package(item: Publication):
    source, _ = item.sources[0]
    if source.is_file():
        yield source
        return
    with tempfile.TemporaryDirectory(prefix="starry-pack-") as tmp:
        destination = Path(tmp) / item.filename
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for directory, prefix in item.sources:
                for path in sorted(directory.rglob("*")):
                    if path.is_symlink():
                        raise ValueError(f"阅读器目录包含符号链接：{path}")
                    if path.is_dir():
                        continue
                    if not path.is_file():
                        raise ValueError(f"阅读器目录包含特殊文件：{path}")
                    relative = path.relative_to(directory).as_posix()
                    archive.write(path, f"{prefix}/{relative}" if prefix else relative)
        yield destination


def plan_book(args: argparse.Namespace, source: Path) -> list[Publication]:
    if source.is_dir():
        check_reader(source)
    elif not source.is_file() or not zipfile.is_zipfile(source):
        raise ValueError(f"需要阅读器目录或教材 ZIP：{source}")
    data = read_metadata(source) if not args.title or (args.chapter_id and not args.chapter_title) else {}
    title = args.title or book_title(data)
    entry, chapter_title = "", ""
    if args.chapter_id:
        entry, inferred = chapter_metadata(data, source.name, args.chapter_id)
        chapter_title = args.chapter_title or inferred
    prefix = entry or args.entry_prefix
    if prefix and any(not part or part.startswith(".") or "\\" in part for part in prefix.split("/")):
        raise ValueError("--entry-prefix 需要安全的相对目录名")
    return [Publication([(source, prefix)], title, entry, chapter_title, args.sort_order)]


def plan_batch(args: argparse.Namespace, source: Path) -> list[Publication]:
    if not source.is_dir():
        raise ValueError("publish-all 需要包含多个阅读器子目录的交付目录")
    chapters = []
    full_book = None
    book_ids = set()
    entries = set()
    for directory in sorted(source.iterdir()):
        if not directory.is_dir() or not ((directory / "index.html").exists() or (directory / "data/data.js").exists()):
            continue
        check_reader(directory)
        data = read_metadata(directory)
        if isinstance(data.get("book"), str):
            book_ids.add(data["book"])
        title = args.title or book_title(data)
        if directory.name == "all":
            full_book = Publication([(directory, "")], title)
            continue
        entry, chapter_title = chapter_metadata(data, directory.name)
        if entry.casefold() in entries:
            raise ValueError(f"不同交付目录声明了相同的章节 {entry}，请为本次发布选择一份")
        entries.add(entry.casefold())
        chapters.append(Publication([(directory, entry)], title, entry, chapter_title))
    if len(book_ids) > 1:
        raise ValueError("交付目录中包含不同教材，请按书分别发布")
    if not chapters:
        raise ValueError("交付目录没有可发布的章节子目录，请检查 index.html 与 data/data.js")
    chapters.sort(key=lambda item: [int(part) if part.isdigit() else part.casefold()
                                    for part in re.split(r"(\d+)", item.chapter_id)])
    if full_book is None:
        full_book = Publication([item.sources[0] for item in chapters], chapters[0].title)
    for index, item in enumerate(chapters, 1):
        item.title = full_book.title
        item.sort_order = index
    return [full_book, *chapters]


def stream_multipart_upload(
    server_url: str,
    endpoint: str,
    token: str,
    fields: dict[str, str],
    file_field: str,
    file_path: Path,
    upload_filename: str,
) -> dict[str, object]:
    """Stream multipart/form-data upload using stdlib http.client (constant memory)."""
    parsed = urlsplit(server_url.rstrip("/") + endpoint)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"无效的服务端地址：{server_url}")
    boundary = f"----StarryBoundary{uuid.uuid4().hex}"
    prefix_parts: list[bytes] = []
    for key, val in fields.items():
        prefix_parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{val}\r\n".encode("utf-8")
        )
    prefix_parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{upload_filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
    )
    prefix = b"".join(prefix_parts)
    suffix = f"\r\n--{boundary}--\r\n".encode("utf-8")
    file_size = file_path.stat().st_size
    total_len = len(prefix) + file_size + len(suffix)

    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parsed.hostname, parsed.port, timeout=300)
    try:
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        conn.putrequest("POST", path)
        conn.putheader("Authorization", f"Bearer {token}")
        conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        conn.putheader("Content-Length", str(total_len))
        conn.endheaders()
        conn.send(prefix)
        with file_path.open("rb") as fh:
            while chunk := fh.read(CHUNK_BYTES):
                conn.send(chunk)
        conn.send(suffix)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise RuntimeError(f"上传失败 (HTTP {resp.status}): {body}")
        return json.loads(body) if body else {}
    finally:
        conn.close()


def cmd_book(args: argparse.Namespace) -> int:
    source = Path(args.source).expanduser().resolve()
    identifier(args.book_id, "教材")
    identifier(args.version, "版本")
    if args.cover_color is not None and not re.fullmatch(r"#[a-fA-F0-9]{6}", args.cover_color):
        raise ValueError("--cover-color 请使用六位十六进制颜色")
    items = plan_batch(args, source) if args.command == "publish-all" else plan_book(args, source)
    common = {"book_id": args.book_id, "version": args.version, "published": "false" if args.draft else "true"}
    common.update({key: getattr(args, key) for key in ("description", "subject", "cover_color")
                   if getattr(args, key) is not None})
    plan = []
    for item in items:
        fields = {**common, "title": item.title, "chapter_id": item.chapter_id,
                  "chapter_title": item.chapter_title, "sort_order": str(item.sort_order)}
        if args.dry_run:
            plan.append({**fields, "filename": item.filename, "sources": [str(path) for path, _ in item.sources]})
            continue
        with package(item) as upload:
            local_sha = sha256_file(upload)
            result = stream_multipart_upload(args.server, "/api/admin/books/upload", args.token,
                                             fields, "file", upload, item.filename)
        remote_sha = result["chapter"]["sha256"] if item.chapter_id else result["book"]["archive_sha256"]
        if remote_sha != local_sha:
            raise RuntimeError(f"{item.filename} 的 SHA-256 不一致：本地 {local_sha} != 远端 {remote_sha}")
        print(json.dumps({"ok": True, "filename": item.filename, "sha256": local_sha, "response": result},
                         ensure_ascii=False))
    if args.dry_run:
        print(json.dumps({"dry_run": True, "items": plan}, ensure_ascii=False, indent=2))
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    src = Path(args.source).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"找不到安装包文件：{src}")
    local_sha = sha256_file(src)
    fields = {
        "version": args.version,
        "platform": args.platform,
        "notes": args.notes or "",
        "published": "false" if args.draft else "true",
    }
    if args.dry_run:
        item = {**fields, "filename": src.name, "source": str(src), "sha256": local_sha}
        print(json.dumps({"dry_run": True, "items": [item]}, ensure_ascii=False, indent=2))
        return 0
    result = stream_multipart_upload(
        args.server,
        "/api/admin/releases/upload",
        args.token,
        fields,
        "file",
        src,
        src.name,
    )
    remote_sha = result["release"]["sha256"]
    if remote_sha != local_sha:
        raise RuntimeError(f"SHA-256 不一致：本地 {local_sha} != 远端 {remote_sha}")
    print(json.dumps({"ok": True, "sha256": local_sha, "response": result}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Publish books or desktop releases to Starry.")
    parser.add_argument(
        "--server",
        default=os.environ.get("STARRY_SERVER_URL", "https://starry.xn--fiqy8y78zk5k.com"),
        help="Starry 服务端地址（默认取 STARRY_SERVER_URL）",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("STARRY_ADMIN_TOKEN", ""),
        help="管理员令牌（默认取 STARRY_ADMIN_TOKEN）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    book_options = argparse.ArgumentParser(add_help=False)
    book_options.add_argument("source", help="教材目录、ZIP 或 publish-all 的交付目录")
    book_options.add_argument("--book-id", required=True)
    book_options.add_argument("--title", help="书名，默认读取 data/data.js")
    book_options.add_argument("--version", required=True)
    book_options.add_argument("--description")
    book_options.add_argument("--subject")
    book_options.add_argument("--cover-color")
    book_options.add_argument("--draft", action="store_true", help="仅上传不立即公开上架")
    book_options.add_argument("--dry-run", action="store_true", help="离线列出上传计划")
    book_options.set_defaults(func=cmd_book)

    p_book = sub.add_parser("book", parents=[book_options], help="打包并上传教材整书或单章 ZIP")
    p_book.add_argument("--chapter-id", default="")
    p_book.add_argument("--chapter-title", help="章节名称，默认读取 data/data.js")
    p_book.add_argument("--entry-prefix", default="", help="目录打包时的顶层前缀，单章默认同 chapter-id")
    p_book.add_argument("--sort-order", type=int, default=0)
    sub.add_parser("publish-all", parents=[book_options], help="发布同一本教材的整书包及所有章节包")

    p_rel = sub.add_parser("release", help="上传桌面端安装包")
    p_rel.add_argument("source", help="安装包文件路径（AppImage / deb / exe 等）")
    p_rel.add_argument("--version", required=True)
    p_rel.add_argument("--platform", required=True, choices=["linux-appimage", "linux-deb", "win-nsis", "win-x64", "macos-arm64", "macos-x64"])
    p_rel.add_argument("--notes", default="")
    p_rel.add_argument("--draft", action="store_true")
    p_rel.add_argument("--dry-run", action="store_true", help="离线检查安装包并显示上传计划")
    p_rel.set_defaults(func=cmd_release)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.token and not getattr(args, "dry_run", False):
        print("错误：请通过 --token 或环境变量 STARRY_ADMIN_TOKEN 提供管理员令牌。", file=sys.stderr)
        return 2
    try:
        return args.func(args)
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
