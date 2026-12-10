"""Tests for Starry FastAPI backend: catalog, releases, auth, and storage safety."""
from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SERVER_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = SERVER_ROOT.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def make_book_zip(entries: list[str] = ("CH01",)) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for entry in entries:
            zf.writestr(f"{entry}/index.html", f"<html><body>{entry}</body></html>")
            zf.writestr(
                f"{entry}/data/data.js",
                "window.__DATA__ = " + json.dumps({"book": "linear-algebra-trial", "tree": [{"id": entry, "title": entry}], "units": {}}) + ";",
            )
    return buf.getvalue()


def make_settings(tmp_path: Path, *, admin_token: str = "test-secret-token", accel: str = "") -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        admin_token=admin_token,
        public_base_url="https://starry.xn--fiqy8y78zk5k.com",
        nginx_accel_prefix=accel,
        max_book_upload_bytes=10 * 1024 * 1024,
        max_release_upload_bytes=10 * 1024 * 1024,
    )


def auth_headers(token: str = "test-secret-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_health_and_empty_public_endpoints(tmp_path: Path) -> None:
    client = TestClient(create_app(make_settings(tmp_path)))
    assert client.get("/api/health").json() == {"status": "ok", "books": 0, "releases": 0}
    assert client.get("/catalog.json").json() == {"books": []}
    assert client.get("/releases/latest.json").json()["version"] is None
    assert client.get("/").status_code == 200
    assert client.get("/admin").status_code == 200


def test_admin_auth_guards(tmp_path: Path) -> None:
    disabled_client = TestClient(create_app(make_settings(tmp_path, admin_token="")))
    assert disabled_client.get("/api/admin/overview").status_code == 503

    client = TestClient(create_app(make_settings(tmp_path)))
    assert client.get("/api/admin/overview").status_code == 401
    assert client.get("/api/admin/overview", headers=auth_headers("wrong")).status_code == 403
    assert client.get("/api/admin/overview", headers=auth_headers()).status_code == 200


def test_book_chapter_upload_catalog_download_and_lifecycle(tmp_path: Path) -> None:
    client = TestClient(create_app(make_settings(tmp_path)))
    ch1_bytes = make_book_zip(["CH01"])
    all_bytes = make_book_zip(["CH01", "CH02"])

    res_ch = client.post(
        "/api/admin/books/upload",
        headers=auth_headers(),
        data={
            "book_id": "linear-algebra-trial",
            "title": "线性代数",
            "version": "v1",
            "chapter_id": "CH01",
            "chapter_title": "向量",
            "sort_order": "1",
        },
        files={"file": ("CH01.zip", ch1_bytes, "application/zip")},
    )
    assert res_ch.status_code == 200, res_ch.text

    res_all = client.post(
        "/api/admin/books/upload",
        headers=auth_headers(),
        data={
            "book_id": "linear-algebra-trial",
            "title": "线性代数",
            "version": "v1",
        },
        files={"file": ("all.zip", all_bytes, "application/zip")},
    )
    assert res_all.status_code == 200, res_all.text

    catalog = client.get("/catalog.json").json()
    assert len(catalog["books"]) == 1
    book = catalog["books"][0]
    assert book["id"] == "linear-algebra-trial"
    assert book["archive"]["sha256"] == hashlib.sha256(all_bytes).hexdigest()
    assert book["chapters"][0]["id"] == "CH01"
    assert book["chapters"][0]["sha256"] == hashlib.sha256(ch1_bytes).hexdigest()

    # Cross-check catalog.json with real desktop/dist/catalog.js parseCatalog()
    desktop_catalog_js = REPO_ROOT / "desktop" / "dist" / "catalog.js"
    if desktop_catalog_js.is_file():
        node_check = subprocess.run(
            [
                "node",
                "--input-type=module",
                "-e",
                (
                    f"import {{ parseCatalog }} from {json.dumps(desktop_catalog_js.as_uri())};"
                    f"const parsed = parseCatalog({json.dumps(catalog)}, 'https://starry.xn--fiqy8y78zk5k.com/catalog.json');"
                    "if (parsed.books.length !== 1) process.exit(1);"
                    "if (!parsed.books[0].archive.url.startsWith('https://starry.xn--fiqy8y78zk5k.com/packages/')) process.exit(2);"
                ),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert node_check.returncode == 0, node_check.stderr

    dl = client.get("/" + book["chapters"][0]["url"])
    assert dl.status_code == 200
    assert dl.content == ch1_bytes

    # Unpublish hides from public catalog but keeps in admin overview
    assert client.patch(
        "/api/admin/books/linear-algebra-trial",
        headers=auth_headers(),
        json={"published": False},
    ).status_code == 200
    assert client.get("/catalog.json").json() == {"books": []}
    assert len(client.get("/api/admin/overview", headers=auth_headers()).json()["books"]) == 1

    # Delete removes metadata and files from disk
    assert client.delete("/api/admin/books/linear-algebra-trial", headers=auth_headers()).status_code == 200
    assert client.get("/" + book["chapters"][0]["url"]).status_code == 404


def test_reject_unsafe_or_invalid_book_zips(tmp_path: Path) -> None:
    client = TestClient(create_app(make_settings(tmp_path)))

    # Not a zip
    r1 = client.post(
        "/api/admin/books/upload",
        headers=auth_headers(),
        data={"book_id": "alg", "title": "线代", "version": "v1"},
        files={"file": ("bad.zip", b"not-a-zip", "application/zip")},
    )
    assert r1.status_code == 400

    # Path traversal inside zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.html", "x")
        zf.writestr("index.html", "x")
        zf.writestr("data/data.js", "x")
    r2 = client.post(
        "/api/admin/books/upload",
        headers=auth_headers(),
        data={"book_id": "alg", "title": "线代", "version": "v1"},
        files={"file": ("evil.zip", buf.getvalue(), "application/zip")},
    )
    assert r2.status_code == 400

    # Missing data/data.js
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("index.html", "x")
    r3 = client.post(
        "/api/admin/books/upload",
        headers=auth_headers(),
        data={"book_id": "alg", "title": "线代", "version": "v1"},
        files={"file": ("incomplete.zip", buf2.getvalue(), "application/zip")},
    )
    assert r3.status_code == 400


def test_release_upload_and_nginx_accel_redirect(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, accel="/_internal_files")
    client = TestClient(create_app(settings))
    payload = b"fake-appimage-binary-content"

    res = client.post(
        "/api/admin/releases/upload",
        headers=auth_headers(),
        data={"version": "0.1.0", "platform": "linux-appimage", "notes": "首发"},
        files={"file": ("AIStudy-Reader-0.1.0-x86_64.AppImage", payload, "application/octet-stream")},
    )
    assert res.status_code == 200, res.text

    latest = client.get("/releases/latest.json").json()
    assert latest["version"] == "0.1.0"
    assert latest["notes"] == "首发"
    assert len(latest["artifacts"]) == 1
    art = latest["artifacts"][0]
    assert art["sha256"] == hashlib.sha256(payload).hexdigest()

    # In Nginx accel mode, server returns X-Accel-Redirect instead of streaming body
    dl = client.get("/" + art["url"])
    assert dl.status_code == 200
    assert dl.headers["X-Accel-Redirect"] == f"/_internal_files/{art['url']}"
    assert dl.content == b""

    # Reject bad platform and bad extension
    bad_plat = client.post(
        "/api/admin/releases/upload",
        headers=auth_headers(),
        data={"version": "0.1.0", "platform": "android"},
        files={"file": ("app.apk", b"x", "application/octet-stream")},
    )
    assert bad_plat.status_code == 400


def test_catalog_tracks_each_assets_edition_during_staggered_uploads(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_app(settings))

    def upload(version: str, chapter: str = "") -> None:
        response = client.post(
            "/api/admin/books/upload",
            headers=auth_headers(),
            data={"book_id": "linear-algebra-trial", "title": "线性代数", "version": version, "chapter_id": chapter},
            files={"file": ("package.zip", make_book_zip([chapter] if chapter else ["CH01", "CH02"]), "application/zip")},
        )
        assert response.status_code == 200, response.text

    def catalog() -> dict:
        book, = client.get("/catalog.json").json()["books"]
        return book

    for chapter in ("", "CH01", "CH02"):
        upload("v1", chapter)
    old = catalog()
    old_urls = [old["archive"]["url"], *[chapter["url"] for chapter in old["chapters"]]]
    upload("v2", "CH01")
    # Reopen an existing database containing both editions' package paths.
    client = TestClient(create_app(settings))
    partial = catalog()
    assert partial["version"] == "v2" and "archive" not in partial
    assert [chapter["id"] for chapter in partial["chapters"]] == ["CH01"]
    assert partial["chapters"][0]["url"] == "packages/linear-algebra-trial/v2/CH01.zip"
    admin_book, = client.get("/api/admin/overview", headers=auth_headers()).json()["books"]
    assert not admin_book["archive_relpath"]
    assert [chapter["chapter_id"] for chapter in admin_book["chapters"]] == ["CH01"]
    assert all(client.get("/" + url).status_code == 200 for url in old_urls)

    upload("v2", "CH02")
    chapters = catalog()["chapters"]
    assert [chapter["id"] for chapter in chapters] == ["CH01", "CH02"]
    for chapter in chapters:
        assert chapter["url"] == f"packages/linear-algebra-trial/v2/{chapter['id']}.zip"
        assert hashlib.sha256(client.get("/" + chapter["url"]).content).hexdigest() == chapter["sha256"]
    upload("v2")
    assert catalog()["archive"]["url"] == "packages/linear-algebra-trial/v2/all.zip"


def test_portal_assets_library_metadata_and_admin_editor(tmp_path: Path) -> None:
    client = TestClient(create_app(make_settings(tmp_path)))
    home = client.get("/")
    assert home.status_code == 200
    for anchor in ("features", "library", "downloads"):
        assert f'id="{anchor}"' in home.text
    for asset in ("portal.js", "portal.css", "admin.js", "admin.css"):
        assert client.get("/static/" + asset).status_code == 200
    for name in ("01-open-default.png", "04-chat-floating.png", "05-chat-docked.png"):
        source = REPO_ROOT / "desktop/test-artifacts/ux-review" / name
        asset = client.get("/static/showcase/" + name)
        assert asset.content == source.read_bytes()
        assert "max-age=" in asset.headers["cache-control"] and asset.headers["content-type"] == "image/png"

    upload = client.post(
        "/api/admin/books/upload", headers=auth_headers(),
        data={"book_id": "math", "title": "数学", "version": "v1", "subject": "基础学科"},
        files={"file": ("book.zip", make_book_zip(["CH01", "CH02"]), "application/zip")},
    )
    assert upload.status_code == 200
    assert client.patch("/api/admin/books/math", headers=auth_headers(), json={
        "description": "两章入门课", "cover_color": "#805932",
    }).status_code == 200
    item, = client.get("/api/library").json()["books"]
    assert item["ready"]
    assert [ch["id"] for ch in item["reader_chapters"]] == ["CH01", "CH02"]
    assert (item["description"], item["cover_color"], item["subject"]) == ("两章入门课", "#805932", "基础学科")
    assert "/preview/math/v1/CH02/index.html" in client.get("/read/math?chapter=CH02").text
    admin = client.get("/admin")
    assert admin.status_code == 200
    for field in ("subject", "description", "cover_color"):
        assert f'name="{field}"' in admin.text
