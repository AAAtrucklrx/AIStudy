#!/usr/bin/env python3
"""Local CLI for packaging and publishing books or desktop releases to Starry."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

CHUNK_BYTES = 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def pack_reader_dir(source_dir: Path, entry_prefix: str | None) -> Path:
    """Pack a reader directory into a temporary ZIP matching desktop/src/library.ts."""
    if not (source_dir / "index.html").is_file() or not (source_dir / "data" / "data.js").is_file():
        raise ValueError(f"目录 {source_dir} 缺少 index.html 或 data/data.js")
    tmp = tempfile.NamedTemporaryFile(prefix="starry-pack-", suffix=".zip", delete=False)
    tmp.close()
    zip_path = Path(tmp.name)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(source_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(source_dir).as_posix()
            arcname = f"{entry_prefix}/{rel}" if entry_prefix else rel
            zf.write(file_path, arcname)
    return zip_path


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
    src = Path(args.source).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"找不到路径：{src}")
    temp_zip: Path | None = None
    try:
        if src.is_dir():
            prefix = args.chapter_id or args.entry_prefix or None
            temp_zip = pack_reader_dir(src, prefix)
            upload_path = temp_zip
            upload_name = f"{args.chapter_id or 'all'}.zip"
        else:
            upload_path = src
            upload_name = src.name
        local_sha = sha256_file(upload_path)
        fields = {
            "book_id": args.book_id,
            "title": args.title,
            "version": args.version,
            "chapter_id": args.chapter_id or "",
            "chapter_title": args.chapter_title or "",
            "sort_order": str(args.sort_order),
            "published": "false" if args.draft else "true",
        }
        result = stream_multipart_upload(
            args.server,
            "/api/admin/books/upload",
            args.token,
            fields,
            "file",
            upload_path,
            upload_name,
        )
        remote_sha = (
            result["chapter"]["sha256"]
            if args.chapter_id and isinstance(result.get("chapter"), dict)
            else result["book"]["archive_sha256"]
        )
        if remote_sha != local_sha:
            raise RuntimeError(f"SHA-256 不一致：本地 {local_sha} != 远端 {remote_sha}")
        print(json.dumps({"ok": True, "sha256": local_sha, "response": result}, ensure_ascii=False, indent=2))
        return 0
    finally:
        if temp_zip and temp_zip.exists():
            temp_zip.unlink(missing_ok=True)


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

    p_book = sub.add_parser("book", help="打包并上传教材整书或单章 ZIP")
    p_book.add_argument("source", help="教材目录或已打包好的 ZIP 路径")
    p_book.add_argument("--book-id", required=True)
    p_book.add_argument("--title", required=True)
    p_book.add_argument("--version", required=True)
    p_book.add_argument("--chapter-id", default="")
    p_book.add_argument("--chapter-title", default="")
    p_book.add_argument("--entry-prefix", default="", help="目录打包时的顶层前缀，单章默认同 chapter-id")
    p_book.add_argument("--sort-order", type=int, default=0)
    p_book.add_argument("--draft", action="store_true", help="仅上传不立即公开上架")
    p_book.set_defaults(func=cmd_book)

    p_rel = sub.add_parser("release", help="上传桌面端安装包")
    p_rel.add_argument("source", help="安装包文件路径（AppImage / deb / exe 等）")
    p_rel.add_argument("--version", required=True)
    p_rel.add_argument("--platform", required=True, choices=["linux-appimage", "linux-deb", "win-x64", "macos-arm64", "macos-x64"])
    p_rel.add_argument("--notes", default="")
    p_rel.add_argument("--draft", action="store_true")
    p_rel.set_defaults(func=cmd_release)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.token:
        print("错误：请通过 --token 或环境变量 STARRY_ADMIN_TOKEN 提供管理员令牌。", file=sys.stderr)
        return 2
    try:
        return args.func(args)
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
