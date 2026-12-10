"""End-to-end test for server/scripts/publish.py against a live local uvicorn instance."""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

SERVER_ROOT = Path(__file__).resolve().parent.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from scripts import publish  # noqa: E402


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_publish_cli_packs_directory_and_uploads_release(tmp_path: Path) -> None:
    port = free_port()
    token = "cli-test-token"
    app = create_app(
        Settings(
            data_dir=tmp_path / "srv-data",
            admin_token=token,
            public_base_url=f"http://127.0.0.1:{port}",
            nginx_accel_prefix="",
            max_book_upload_bytes=10 * 1024 * 1024,
            max_release_upload_bytes=10 * 1024 * 1024,
        )
    )
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started

    try:
        # Prepare a chapter reader directory
        ch_dir = tmp_path / "CH01"
        (ch_dir / "data").mkdir(parents=True)
        (ch_dir / "index.html").write_text("<html><body>CH01</body></html>", encoding="utf-8")
        (ch_dir / "data" / "data.js").write_text(
            "window.__DATA__ = " + json.dumps({"book": "linear-algebra-trial", "tree": [], "units": {}}) + ";",
            encoding="utf-8",
        )

        rc_book = publish.main(
            [
                "--server", f"http://127.0.0.1:{port}",
                "--token", token,
                "book", str(ch_dir),
                "--book-id", "linear-algebra-trial",
                "--title", "线性代数",
                "--version", "v1",
                "--chapter-id", "CH01",
                "--chapter-title", "向量",
            ]
        )
        assert rc_book == 0

        installer = tmp_path / "AIStudy-Reader-0.1.0-x86_64.AppImage"
        installer.write_bytes(b"appimage-bytes-for-cli-test")
        rc_rel = publish.main(
            [
                "--server", f"http://127.0.0.1:{port}",
                "--token", token,
                "release", str(installer),
                "--version", "0.1.0",
                "--platform", "linux-appimage",
                "--notes", "CLI 发布测试",
            ]
        )
        assert rc_rel == 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def write_reader(path: Path, chapter_id: str, chapter_title: str) -> None:
    (path / "data").mkdir(parents=True)
    (path / "index.html").write_text("<html>讲义</html>", encoding="utf-8")
    payload = {"book": "math", "display_title": "线性代数", "tree": [{"id": chapter_id, "title": chapter_title}]}
    (path / "data/data.js").write_text(
        "/* 生成的阅读器数据 */\nwindow.__DATA__ = " + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8",
    )


def test_publish_all_dry_run_is_offline_and_uses_reader_ids(tmp_path, monkeypatch, capsys):
    write_reader(tmp_path / "CH02-latest", "CH02", "空间")
    write_reader(tmp_path / "CH01-S03-latest", "CH01", "向量")
    monkeypatch.delenv("STARRY_ADMIN_TOKEN", raising=False)
    def no_upload(*args):
        raise AssertionError("dry-run attempted upload")
    monkeypatch.setattr(publish, "stream_multipart_upload", no_upload)
    assert publish.main(["publish-all", str(tmp_path), "--book-id", "math", "--version", "v1", "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [item["filename"] for item in plan["items"]] == ["all.zip", "CH01.zip", "CH02.zip"]
    assert plan["items"][0]["title"] == "线性代数"
    assert plan["items"][1]["chapter_title"] == "向量"
    write_reader(tmp_path / "duplicate", "CH01", "另一份向量")
    assert publish.main(["publish-all", str(tmp_path), "--book-id", "math", "--version", "v1", "--dry-run"]) == 1


def test_batch_full_and_single_archives_match_and_roundtrip_metadata(tmp_path, monkeypatch):
    import zipfile
    write_reader(tmp_path / "unit-one", "CH01", "向量")
    write_reader(tmp_path / "unit-two", "CH02", "空间")
    calls = []
    def inspect_upload(server, endpoint, token, fields, file_field, path, filename):
        with zipfile.ZipFile(path) as archive:
            calls.append((dict(fields), {name: archive.read(name) for name in archive.namelist()}))
        key = "chapter" if fields["chapter_id"] else "book"
        return {key: {"sha256" if key == "chapter" else "archive_sha256": publish.sha256_file(path)}}
    monkeypatch.setattr(publish, "stream_multipart_upload", inspect_upload)
    assert publish.main(["--token", "test", "publish-all", str(tmp_path), "--book-id", "math", "--version", "v1",
                         "--description", "一份讲义", "--subject", "数学", "--cover-color", "#405627"]) == 0
    whole, first, second = calls
    assert whole[1] == first[1] | second[1]
    assert set(whole[1]) == {"CH01/index.html", "CH01/data/data.js", "CH02/index.html", "CH02/data/data.js"}
    assert whole[0]["description"] == "一份讲义" and whole[0]["cover_color"] == "#405627"
    assert first[0]["chapter_title"] == "向量" and second[0]["chapter_title"] == "空间"


def test_single_zip_infers_titles_and_explicit_title_wins(tmp_path, monkeypatch, capsys):
    import zipfile
    reader = tmp_path / "reader"
    write_reader(reader, "CH05", "矩阵")
    archive = tmp_path / "chapter.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for name in ["index.html", "data/data.js"]:
            zf.write(reader / name, "CH05/" + name)
    args = ["book", str(archive), "--book-id", "math", "--chapter-id", "CH05", "--version", "v1", "--dry-run"]
    monkeypatch.delenv("STARRY_ADMIN_TOKEN", raising=False)
    assert publish.main(args) == 0
    item, = json.loads(capsys.readouterr().out)["items"]
    assert item["title"] == "线性代数" and item["chapter_title"] == "矩阵"
    assert publish.main(args + ["--title", "试读讲义", "--chapter-title", "自定义章名"]) == 0
    item, = json.loads(capsys.readouterr().out)["items"]
    assert item["title"] == "试读讲义" and item["chapter_title"] == "自定义章名"


def test_invalid_metadata_is_not_executed(tmp_path, monkeypatch):
    write_reader(tmp_path / "CH01", "CH01", "向量")
    (tmp_path / "CH01/data/data.js").write_text('window.__DATA__ = runCode();', encoding="utf-8")
    monkeypatch.delenv("STARRY_ADMIN_TOKEN", raising=False)
    assert publish.main(["book", str(tmp_path / "CH01"), "--book-id", "math", "--version", "v1", "--dry-run"]) == 1


def test_release_windows_nsis_can_dry_run_without_token(tmp_path, monkeypatch, capsys):
    installer = tmp_path / "Starry-Setup-0.1.1.exe"
    installer.write_bytes(b"test windows installer")
    monkeypatch.delenv("STARRY_ADMIN_TOKEN", raising=False)
    assert publish.main(["release", str(installer), "--version", "0.1.1", "--platform", "win-nsis", "--dry-run"]) == 0
    item, = json.loads(capsys.readouterr().out)["items"]
    assert item["platform"] == "win-nsis" and item["sha256"] == publish.sha256_file(installer)
