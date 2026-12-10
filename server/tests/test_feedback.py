"""Reader reports retain their original context across publication changes."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from test_server import auth_headers, create_app, make_settings


REPORT = {
    "book_id": "math", "version": "v1", "entry": "CH01", "unit_id": "U1",
    "block_id": "b-1", "selected_text": "向量 x", "note": "公式缺少下标",
    "client_version": "0.1.0",
}


def test_feedback_lifecycle_and_database_upgrade(tmp_path):
    settings = make_settings(tmp_path)
    # Keep a pre-upgrade book. The feedback migration must be additive.
    app = create_app(settings)
    app.state.store.upsert_book(book_id="math", title="数学", version="v1")
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("DROP TABLE IF EXISTS feedback")
    client = TestClient(create_app(settings))
    assert client.get("/api/admin/overview", headers=auth_headers()).json()["books"][0]["id"] == "math"

    submission = client.post("/api/feedback", json=REPORT)
    assert submission.status_code == 201, submission.text
    report_id = submission.json()["id"]
    listing = "/api/admin/feedback"
    detail = f"{listing}/{report_id}"
    auth = auth_headers()
    assert client.get(listing).status_code == 401
    assert client.patch(detail, headers=auth_headers("wrong"), json={"status": "resolved"}).status_code == 403

    rows = client.get(listing, params={"status": "open"}, headers=auth).json()["feedback"]
    assert len(rows) == 1
    assert {key: rows[0][key] for key in REPORT} == REPORT
    assert rows[0]["status"] == "open" and rows[0]["created_at"] and rows[0]["resolved_at"] is None
    resolved = client.patch(detail, headers=auth, json={"status": "resolved"}).json()["feedback"]
    assert resolved["resolved_at"] and resolved["status"] == "resolved"
    assert client.get(listing + "?status=open", headers=auth).json()["feedback"] == []
    # Reopening after a service restart clears the timestamp.
    client = TestClient(create_app(settings))
    assert client.get(listing + "?status=resolved", headers=auth).json()["feedback"] == [resolved]
    reopened = client.patch(detail, headers=auth, json={"status": "open"}).json()["feedback"]
    assert reopened["resolved_at"] is None and reopened["status"] == "open"
    assert client.patch(detail, headers=auth, json={"status": "unknown"}).status_code == 422
    assert client.get(listing + "?status=yes", headers=auth).status_code == 422
    assert client.patch(listing + "/999", headers=auth, json={"status": "open"}).status_code == 404


@pytest.mark.parametrize(("field", "value"), [
    ("book_id", " "), ("book_id", "x" * 97), ("version", "x" * 97),
    ("entry", "x" * 97), ("unit_id", "x" * 257), ("block_id", "x" * 257),
    ("selected_text", "x" * 4001), ("note", " "), ("note", "x" * 2001),
    ("client_version", "x" * 97),
])
def test_feedback_validates_fields(tmp_path, field, value):
    client = TestClient(create_app(make_settings(tmp_path)))
    assert client.post("/api/feedback", json={**REPORT, field: value}).status_code == 422
    assert client.get("/api/admin/feedback", headers=auth_headers()).json()["feedback"] == []


def test_feedback_rejects_oversized_body(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path)))
    response = client.post("/api/feedback", content=iter([b" " * 1024] * 100))
    assert response.status_code == 413
    assert client.get("/api/admin/feedback", headers=auth_headers()).json()["feedback"] == []


def test_feedback_rate_limit_is_per_client_and_expires(tmp_path, monkeypatch):
    now = [120.0]
    monkeypatch.setattr("app.main.monotonic", lambda: now[0])
    app = create_app(make_settings(tmp_path))
    client = TestClient(app)
    for _ in range(10):
        assert client.post("/api/feedback", json=REPORT).status_code == 201
    limited = client.post("/api/feedback", json=REPORT)
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
    assert TestClient(app, client=("another", 1)).post("/api/feedback", json=REPORT).status_code == 201
    now[0] += 60
    assert client.post("/api/feedback", json=REPORT).status_code == 201


def test_win_nsis_upload_advertised_in_latest(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path)))
    response = client.post(
        "/api/admin/releases/upload", headers=auth_headers(),
        data={"version": "1.0.0", "platform": "win-nsis"},
        files={"file": ("AIStudy.exe", b"fixture", "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    assert client.get("/releases/latest.json").json()["artifacts"][0]["platform"] == "win-nsis"
