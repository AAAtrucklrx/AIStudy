"""SQLite metadata store for Starry books, chapters, and desktop releases."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    version TEXT NOT NULL,
    archive_relpath TEXT,
    archive_sha256 TEXT,
    archive_size INTEGER NOT NULL DEFAULT 0,
    published INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapters (
    book_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    title TEXT NOT NULL,
    relpath TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    published INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (book_id, chapter_id),
    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
);

-- A chapter may also occur inside the full-book archive of this edition.
-- Remember its withdrawal after removing its standalone row.
CREATE TABLE IF NOT EXISTS deleted_preview_entries (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    version TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    PRIMARY KEY (book_id, version, chapter_id)
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    version TEXT NOT NULL,
    entry TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    selected_text TEXT NOT NULL,
    note TEXT NOT NULL,
    client_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS releases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL,
    platform TEXT NOT NULL,
    filename TEXT NOT NULL,
    relpath TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    published INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE (version, platform)
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(books)")}
            for name, definition in (
                ("description", "TEXT NOT NULL DEFAULT ''"),
                ("subject", "TEXT NOT NULL DEFAULT ''"),
                ("cover_color", "TEXT NOT NULL DEFAULT '#274e3d'"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE books ADD COLUMN {name} {definition}")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def add_feedback(self, fields: dict[str, str]) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO feedback
                    (book_id, version, entry, unit_id, block_id, selected_text, note, client_version, created_at)
                VALUES (:book_id, :version, :entry, :unit_id, :block_id, :selected_text, :note, :client_version, :created_at)
                """,
                {**fields, "created_at": utc_now()},
            )
            return cursor.lastrowid

    def list_feedback(self, status: str | None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback WHERE ? IS NULL OR status = ? ORDER BY id DESC",
                (status, status),
            )
            return [dict(row) for row in rows]

    def set_feedback_status(self, report_id: int, status: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE feedback SET status = ?,
                    resolved_at = CASE WHEN ? = 'resolved' THEN COALESCE(resolved_at, ?) END
                WHERE id = ? RETURNING *
                """,
                (status, status, utc_now(), report_id),
            ).fetchone()
            return dict(row) if row else None

    # ── Books & Chapters ──────────────────────────────────────────────

    def upsert_book(
        self,
        *,
        book_id: str,
        title: str,
        version: str,
        archive_relpath: str | None = None,
        archive_sha256: str | None = None,
        archive_size: int | None = None,
        published: bool | None = None,
        preserve_publication: bool = False,
        chapter: dict[str, Any] | None = None,
        description: str | None = None,
        subject: str | None = None,
        cover_color: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO books (
                    id, title, version, description, subject, cover_color, archive_relpath,
                    archive_sha256, archive_size, published, created_at, updated_at
                ) VALUES (
                    :id, :title, :version, COALESCE(:description, ''), COALESCE(:subject, ''),
                    COALESCE(:color, '#274e3d'), :path, :sha, COALESCE(:size, 0),
                    COALESCE(:published, 1), :now, :now
                )
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title, version = excluded.version,
                    description = COALESCE(:description, books.description),
                    subject = COALESCE(:subject, books.subject),
                    cover_color = COALESCE(:color, books.cover_color),
                    archive_relpath = COALESCE(:path, books.archive_relpath),
                    archive_sha256 = COALESCE(:sha, books.archive_sha256),
                    archive_size = COALESCE(:size, books.archive_size),
                    published = COALESCE(:updated_publication, books.published),
                    updated_at = excluded.updated_at
                """,
                {
                    "id": book_id, "title": title, "version": version,
                    "description": description, "subject": subject, "color": cover_color,
                    "path": archive_relpath, "sha": archive_sha256, "size": archive_size,
                    "published": published,
                    "updated_publication": None if preserve_publication else published,
                    "now": utc_now(),
                },
            )
            if chapter is not None:
                self._write_chapter(conn, book_id=book_id, **chapter)
            book = self._get_book(conn, book_id)
            assert book is not None
            return book

    def update_book(
        self,
        book_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        subject: str | None = None,
        cover_color: str | None = None,
        published: bool | None = None,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE books SET title = COALESCE(?, title),
                    description = COALESCE(?, description), subject = COALESCE(?, subject),
                    cover_color = COALESCE(?, cover_color), published = COALESCE(?, published),
                    updated_at = ?
                WHERE id = ?
                """,
                (title, description, subject, cover_color, published, utc_now(), book_id),
            )
            return self._get_book(conn, book_id) if cur.rowcount else None

    def set_book_published(self, book_id: str, published: bool) -> dict[str, Any] | None:
        return self.update_book(book_id, published=published)

    def delete_book(self, book_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            book = self._get_book(conn, book_id)
            if book is not None:
                conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
            return book

    @staticmethod
    def _write_chapter(
        conn: sqlite3.Connection,
        *,
        book_id: str,
        chapter_id: str,
        title: str,
        relpath: str,
        sha256: str,
        size_bytes: int,
        sort_order: int = 0,
        published: bool = True,
    ) -> None:
        now = utc_now()
        conn.execute(
            """
            INSERT INTO chapters (
                book_id, chapter_id, title, relpath, sha256,
                size_bytes, sort_order, published, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id, chapter_id) DO UPDATE SET
                title = excluded.title,
                relpath = excluded.relpath,
                sha256 = excluded.sha256,
                size_bytes = excluded.size_bytes,
                sort_order = excluded.sort_order,
                published = excluded.published,
                updated_at = excluded.updated_at
            """,
            (
                book_id,
                chapter_id,
                title,
                relpath,
                sha256,
                size_bytes,
                sort_order,
                1 if published else 0,
                now,
            ),
        )
        conn.execute(
            "DELETE FROM deleted_preview_entries WHERE book_id = ? AND version = ? AND chapter_id = ?",
            (book_id, Path(relpath).parent.name, chapter_id),
        )

    def set_chapter_published(
        self, book_id: str, chapter_id: str, published: bool,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """UPDATE chapters SET published = ?, updated_at = ?
                   WHERE book_id = ? AND chapter_id = ? RETURNING *""",
                (published, utc_now(), book_id, chapter_id),
            ).fetchone()
            return {**dict(row), "published": bool(row["published"])} if row else None

    def delete_chapter(self, book_id: str, chapter_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "DELETE FROM chapters WHERE book_id = ? AND chapter_id = ? RETURNING *",
                (book_id, chapter_id),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "INSERT OR IGNORE INTO deleted_preview_entries (book_id, version, chapter_id) VALUES (?, ?, ?)",
                (book_id, Path(row["relpath"]).parent.name, chapter_id),
            )
            return dict(row)

    def get_book(self, book_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            conn.execute("BEGIN")
            return self._get_book(conn, book_id)

    @staticmethod
    def _get_book(conn: sqlite3.Connection, book_id: str) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            return None
        chapters = conn.execute(
            "SELECT * FROM chapters WHERE book_id = ? ORDER BY sort_order ASC, chapter_id ASC",
            (book_id,),
        ).fetchall()
        data = dict(row)
        data["published"] = bool(data["published"])
        data["chapters"] = [
            {**dict(ch), "published": bool(ch["published"])} for ch in chapters
        ]
        data["deleted_preview_entries"] = [
            item["chapter_id"] for item in conn.execute(
                "SELECT chapter_id FROM deleted_preview_entries WHERE book_id = ? AND version = ?",
                (book_id, row["version"]),
            )
        ]
        return data

    def list_books(self, *, only_published: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            conn.execute("BEGIN")
            if only_published:
                rows = conn.execute(
                    "SELECT * FROM books WHERE published = 1 ORDER BY updated_at DESC, id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM books ORDER BY updated_at DESC, id ASC"
                ).fetchall()
            result: list[dict[str, Any]] = []
            for row in rows:
                book = dict(row)
                book["published"] = bool(book["published"])
                ch_sql = (
                    "SELECT * FROM chapters WHERE book_id = ? AND published = 1 "
                    "ORDER BY sort_order ASC, chapter_id ASC"
                    if only_published
                    else "SELECT * FROM chapters WHERE book_id = ? ORDER BY sort_order ASC, chapter_id ASC"
                )
                chapters = conn.execute(ch_sql, (book["id"],)).fetchall()
                # Chapter uploads advance the book version independently. Keep the
                # stored rows and files for previous editions, but only advertise
                # packages whose stored identity matches this edition.
                prefix = f"packages/{book['id']}/{book['version']}/"
                if book["archive_relpath"] != prefix + "all.zip":
                    book.update(archive_relpath=None, archive_sha256=None, archive_size=0)
                book["chapters"] = [
                    {**dict(ch), "published": bool(ch["published"])}
                    for ch in chapters
                    if ch["relpath"] == f"{prefix}{ch['chapter_id']}.zip"
                ]
                result.append(book)
        return result

    def build_public_catalog(self) -> dict[str, Any]:
        """Build catalog.json strictly conforming to desktop/src/catalog.ts."""
        books_out: list[dict[str, Any]] = []
        for book in self.list_books(only_published=True):
            chapters_out = [
                {
                    "id": ch["chapter_id"],
                    "title": ch["title"],
                    "url": ch["relpath"],
                    "sha256": ch["sha256"],
                }
                for ch in book["chapters"]
            ]
            has_archive = bool(book.get("archive_relpath") and book.get("archive_sha256"))
            if not has_archive and not chapters_out:
                continue
            entry: dict[str, Any] = {
                "id": book["id"],
                "title": book["title"],
                "version": book["version"],
                "description": book["description"],
                "subject": book["subject"],
                "cover_color": book["cover_color"],
                "chapters": chapters_out,
            }
            if has_archive:
                entry["archive"] = {
                    "url": book["archive_relpath"],
                    "sha256": book["archive_sha256"],
                }
            books_out.append(entry)
        return {"books": books_out}

    # ── Desktop Releases ──────────────────────────────────────────────

    def upsert_release(
        self,
        *,
        version: str,
        platform: str,
        filename: str,
        relpath: str,
        sha256: str,
        size_bytes: int,
        notes: str = "",
        published: bool = True,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO releases (
                    version, platform, filename, relpath, sha256,
                    size_bytes, notes, published, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(version, platform) DO UPDATE SET
                    filename = excluded.filename,
                    relpath = excluded.relpath,
                    sha256 = excluded.sha256,
                    size_bytes = excluded.size_bytes,
                    notes = excluded.notes,
                    published = excluded.published,
                    created_at = excluded.created_at
                """,
                (
                    version,
                    platform,
                    filename,
                    relpath,
                    sha256,
                    size_bytes,
                    notes,
                    1 if published else 0,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM releases WHERE version = ? AND platform = ?",
                (version, platform),
            ).fetchone()
        data = dict(row)
        data["published"] = bool(data["published"])
        return data

    def list_releases(self, *, only_published: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            sql = (
                "SELECT * FROM releases WHERE published = 1 ORDER BY created_at DESC, id DESC"
                if only_published
                else "SELECT * FROM releases ORDER BY created_at DESC, id DESC"
            )
            rows = conn.execute(sql).fetchall()
        return [{**dict(r), "published": bool(r["published"])} for r in rows]

    def set_release_published(self, release_id: int, published: bool) -> dict[str, Any] | None:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE releases SET published = ? WHERE id = ?",
                (1 if published else 0, release_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
        data = dict(row)
        data["published"] = bool(data["published"])
        return data

    def delete_release(self, release_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM releases WHERE id = ?", (release_id,))
        data = dict(row)
        data["published"] = bool(data["published"])
        return data

    def build_latest_release(self) -> dict[str, Any]:
        rows = self.list_releases(only_published=True)
        if not rows:
            return {"version": None, "notes": "", "published_at": None, "artifacts": []}
        latest_version = rows[0]["version"]
        latest_rows = [r for r in rows if r["version"] == latest_version]
        notes = next((r["notes"] for r in latest_rows if r["notes"]), "")
        return {
            "version": latest_version,
            "notes": notes,
            "published_at": latest_rows[0]["created_at"],
            "artifacts": [
                {
                    "platform": r["platform"],
                    "filename": r["filename"],
                    "url": r["relpath"],
                    "sha256": r["sha256"],
                    "size_bytes": r["size_bytes"],
                }
                for r in latest_rows
            ],
        }
