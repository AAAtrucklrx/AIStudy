"""Exercise book migration, atomic preview publication and public access at the HTTP boundary."""
import hashlib
import io
import sqlite3
import stat
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from test_server import auth_headers, create_app, make_book_zip, make_settings


BOOK = "/api/admin/books/math"
READ = "/read/math"
PREVIEW = "/preview/math/v1"


def archive(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for name, content in files:
            package.writestr(name, content)
    return buffer.getvalue()


def upload(client, content, **fields):
    return client.post(
        "/api/admin/books/upload", headers=auth_headers(),
        data={"book_id": "math", "title": "数学", "version": "v1", **fields},
        files={"file": ("book.zip", content, "application/zip")},
    )


def patch(client, url, **fields):
    return client.patch(url, json=fields, headers=auth_headers())


def test_legacy_book_migration_is_additive_and_repeatable(tmp_path):
    settings = make_settings(tmp_path)
    settings.data_dir.mkdir()
    with sqlite3.connect(settings.db_path) as db:
        db.executescript("""
            CREATE TABLE books (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, version TEXT NOT NULL,
                archive_relpath TEXT, archive_sha256 TEXT, archive_size INTEGER NOT NULL DEFAULT 0,
                published INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            INSERT INTO books VALUES ('math','数学','v1',NULL,NULL,0,0,'then','then');
        """)
    for _ in range(2):
        client = TestClient(create_app(settings))
        row, = client.get("/api/admin/overview", headers=auth_headers()).json()["books"]
        assert (row["title"], row["description"], row["subject"], row["cover_color"]) == (
            "数学", "", "", "#274e3d",
        )
        assert row["published"] is False
        assert row["created_at"] == row["updated_at"] == "then"


def test_metadata_roundtrip_and_publish_controls(tmp_path):
    config = make_settings(tmp_path)
    client = TestClient(create_app(config))
    package = archive([("index.html", "整书"), ("data/data.js", "window.book = {};")])
    response = upload(client, package, description="教材简介", subject="数学", cover_color="#486385")
    assert response.status_code == 200, response.text
    book = response.json()["book"]
    assert (book["description"], book["subject"], book["cover_color"]) == ("教材简介", "数学", "#486385")
    assert client.get(READ).status_code == 200
    preview = client.get(PREVIEW + "/all/index.html")
    assert preview.text == "整书"
    assert "content-security-policy" in preview.headers
    assert preview.headers["x-content-type-options"] == "nosniff"

    changes = {"title": "矩阵入门", "subject": "线性代数", "description": "新简介", "cover_color": "#765834"}
    assert patch(client, BOOK, **changes).status_code == 200
    assert patch(client, BOOK, published=False).status_code == 200
    assert client.get(READ).status_code == client.get(PREVIEW + "/all/data/data.js").status_code == 404
    assert client.get("/catalog.json").json()["books"] == []
    # Adding a chapter to a draft must preserve the parent publication state and edited metadata.
    assert upload(client, make_book_zip(["CH01"]), title=changes["title"], chapter_id="CH01").status_code == 200
    assert client.get(READ + "?chapter=CH01").status_code == 404
    assert patch(client, BOOK, published=True).status_code == 200
    client = TestClient(create_app(config))
    row, = client.get("/api/admin/overview", headers=auth_headers()).json()["books"]
    assert {name: row[name] for name in changes} == changes
    public, = client.get("/catalog.json").json()["books"]
    assert public["title"] == changes["title"]
    assert public["archive"]["sha256"] == hashlib.sha256(package).hexdigest()

    assert client.delete(BOOK, headers=auth_headers()).status_code == 200
    assert client.get(PREVIEW + "/all/index.html").status_code == client.get(READ).status_code == 404
    assert not (config.data_dir / "preview" / "math").exists()


def test_multi_entry_archive_and_independent_chapter_visibility(tmp_path):
    settings = make_settings(tmp_path)
    client = TestClient(create_app(settings))
    assert upload(client, make_book_zip(["CH01", "CH02"])).status_code == 200
    chapter = BOOK + "/chapters/CH01"
    for entry in ("CH01", "CH02"):
        reader = client.get(READ, params={"chapter": entry})
        assert reader.status_code == 200
        assert f'{PREVIEW}/{entry}/index.html' in reader.text
        assert entry in client.get(f"{PREVIEW}/{entry}/index.html").text

    single = archive([("index.html", "单章修订内容"), ("data/data.js", "window.book = {};")])
    assert upload(client, single, chapter_id="CH01", chapter_title="向量").status_code == 200
    assert client.get(PREVIEW + "/CH01/index.html").text == "单章修订内容"
    assert patch(client, chapter, published=False).status_code == 200
    assert client.get(READ + "?chapter=CH01").status_code == 404
    assert client.get(PREVIEW + "/CH01/data/data.js").status_code == 404
    assert client.get(PREVIEW + "/CH02/index.html").status_code == 200

    assert patch(client, chapter, published=True).status_code == 200
    assert client.get(PREVIEW + "/CH01/index.html").text == "单章修订内容"
    assert client.delete(chapter, headers=auth_headers()).status_code == 200
    assert client.get(PREVIEW + "/CH01/index.html").status_code == 404
    assert client.get(READ + "?chapter=CH01").status_code == 404
    assert client.get(READ + "?chapter=CH02").status_code == 200
    entries = (settings.data_dir / "preview" / "math").rglob("index.html")
    assert all(path.read_text() != "单章修订内容" for path in entries)
    assert not (settings.data_dir / "preview" / "math" / "v1" / "CH01").exists()
    assert client.delete(BOOK, headers=auth_headers()).status_code == 200
    assert not (settings.data_dir / "preview" / "math").exists()


def test_preview_accel_and_version_access(tmp_path):
    settings = make_settings(tmp_path, accel="/_internal_files")
    client = TestClient(create_app(settings))
    assert upload(client, make_book_zip(["CH01"]), chapter_id="CH01").status_code == 200
    url = PREVIEW + "/CH01/index.html"
    response = client.get(url)
    assert response.status_code == 200
    internal = response.headers["x-accel-redirect"]
    assert internal.startswith("/_internal_files/")
    assert (settings.data_dir / internal.removeprefix("/_internal_files/")).is_file()
    assert (settings.data_dir / "preview/math/v1/CH01/index.html").is_file()
    assert response.content == b""
    assert "content-security-policy" in response.headers
    assert client.get(url.replace("/v1/", "/unknown/")).status_code == 404
    assert patch(client, BOOK, published=False).status_code == 200
    assert "x-accel-redirect" not in client.get(url).headers


def static_link():
    member = zipfile.ZipInfo("alias.css")
    member.create_system = 3
    member.external_attr = (stat.S_IFLNK | 0o777) << 16
    return member


@pytest.mark.parametrize("invalid", ["../sibling.css", "/style.css", "script.py", static_link()],
                         ids=["parent", "absolute", "non-static", "symlink"])
def test_rejected_replacement_preserves_previous_archive_and_preview(tmp_path, invalid):
    client = TestClient(create_app(make_settings(tmp_path)))
    original = archive([("index.html", "first"), ("data/data.js", "window.book = {};")])
    assert upload(client, original).status_code == 200
    replacement = archive([("index.html", "second"), ("data/data.js", "{}"), (invalid, "fixture")])
    assert upload(client, replacement).status_code == 400
    assert client.get(PREVIEW + "/all/index.html").text == "first"
    row, = client.get("/catalog.json").json()["books"]
    assert row["archive"]["sha256"] == hashlib.sha256(original).hexdigest()
    assert client.get("/" + row["archive"]["url"]).content == original


@pytest.mark.parametrize("limit", [{"max_preview_files": 2}, {"max_preview_bytes": 256}])
def test_preview_expansion_limits_leave_no_published_files(tmp_path, limit):
    settings = replace(make_settings(tmp_path), **limit)
    client = TestClient(create_app(settings))
    package = archive([("index.html", "test"), ("data/data.js", "{}"), ("style.css", " " * 256)])
    assert upload(client, package).status_code == 400
    assert client.get("/catalog.json").json()["books"] == []
    assert client.get(PREVIEW + "/all/index.html").status_code == 404
    assert not list((settings.data_dir / "preview").rglob("index.html"))


@pytest.mark.parametrize(("peer", "next_status"), [("127.0.0.1", 201), ("::1", 201), ("192.0.2.2", 429)])
def test_feedback_honors_real_ip_only_from_loopback(tmp_path, peer, next_status):
    client = TestClient(create_app(make_settings(tmp_path)), client=(peer, 12345))
    report = {"book_id": "math", "version": "v1", "note": "反馈"}

    def submit(address):
        return client.post("/api/feedback", headers={"X-Real-IP": address}, json=report).status_code

    assert [submit("192.0.2.8") for _ in range(10)] == [201] * 10
    assert submit("192.0.2.8") == 429
    assert submit("192.0.2.9") == next_status


def test_old_zip_is_backfilled_only_when_its_digest_matches(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    package = make_book_zip(["CH01"])
    rel = "packages/math/v1/all.zip"
    stored = settings.data_dir / rel
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"wrong")
    app.state.store.upsert_book(
        book_id="math", title="旧书", version="v1", archive_relpath=rel,
        archive_sha256=hashlib.sha256(package).hexdigest(), archive_size=len(package),
    )
    client = TestClient(app)
    assert client.get(READ).status_code == 404
    stored.write_bytes(package)
    listing, = client.get("/api/library").json()["books"]
    assert listing["preview_pending"] and not listing["ready"]
    assert not (settings.data_dir / "preview").exists()
    assert client.get(READ).status_code == 200
    listing, = client.get("/api/library").json()["books"]
    assert listing["ready"] and not listing["preview_pending"]
    assert (settings.data_dir / "preview/math/v1/CH01/index.html").is_file()


def test_retiring_an_old_chapter_keeps_the_current_archive_entry(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path)))
    package = make_book_zip(["CH01"])
    assert upload(client, package, chapter_id="CH01").status_code == 200
    assert upload(client, package, version="v2").status_code == 200
    assert client.delete(BOOK + "/chapters/CH01", headers=auth_headers()).status_code == 200
    assert client.get("/preview/math/v2/CH01/index.html").status_code == 200


def test_database_failure_rolls_back_package_and_its_aliases(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    client = TestClient(app, raise_server_exceptions=False)
    original = make_book_zip(["CH01", "CH02"])
    assert upload(client, original).status_code == 200
    alias_dir = settings.data_dir / "preview/math/v1"
    original_links = {link.name: link.readlink() for link in alias_dir.iterdir()}
    before = client.get("/catalog.json").json()
    def fail_write(**kwargs):
        raise sqlite3.OperationalError("simulated write failure")
    monkeypatch.setattr(app.state.store, "upsert_book", fail_write)
    replacement = make_book_zip(["CH02", "CH03"])
    assert upload(client, replacement).status_code == 500
    assert client.get("/catalog.json").json() == before
    assert client.get("/packages/math/v1/all.zip").content == original
    assert {link.name: link.readlink() for link in alias_dir.iterdir()} == original_links
    assert client.get(PREVIEW + "/CH01/index.html").status_code == 200
    assert client.get(PREVIEW + "/CH03/index.html").status_code == 404
    assert upload(client, replacement, book_id="new-book").status_code == 500
    assert client.get("/packages/new-book/v1/all.zip").status_code == 404
    assert not list((settings.data_dir / "preview/new-book").rglob("index.html"))


def test_reupload_waits_for_concurrent_book_deletion(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from threading import Event
    from app import main

    client = TestClient(create_app(make_settings(tmp_path)))
    original = make_book_zip(["CH01"])
    replacement = make_book_zip(["CH02"])
    assert upload(client, original).status_code == 200
    deleting, resume_delete, uploading, installed = Event(), Event(), Event(), Event()
    remove_previews = main.remove_book_previews
    publish_upload = main.publish_upload

    def pause_cleanup(*args):
        deleting.set()
        assert resume_delete.wait(timeout=5)
        remove_previews(*args)

    @contextmanager
    def observe_install(*args, **kwargs):
        uploading.set()
        with publish_upload(*args, **kwargs) as stored:
            installed.set()
            yield stored

    monkeypatch.setattr(main, "remove_book_previews", pause_cleanup)
    monkeypatch.setattr(main, "publish_upload", observe_install)
    with ThreadPoolExecutor(max_workers=2) as pool:
        deletion = pool.submit(client.delete, BOOK, headers=auth_headers())
        assert deleting.wait(timeout=5)
        submission = pool.submit(upload, client, replacement)
        try:
            assert uploading.wait(timeout=5)
            assert not installed.wait(timeout=.2)
        finally:
            resume_delete.set()
        assert deletion.result().status_code == submission.result().status_code == 200
    assert client.get("/packages/math/v1/all.zip").content == replacement
    assert client.get(PREVIEW + "/CH02/index.html").status_code == 200
