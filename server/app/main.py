"""FastAPI application for Starry book catalog & desktop release distribution."""
from __future__ import annotations

import hmac
from math import ceil
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from .config import Settings, load_settings
from .db import Store
from .storage import (
    StorageError,
    ensure_within,
    remove_stored_file,
    save_upload_stream,
    validate_ident,
    validate_platform,
    validate_release_filename,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


class PublishToggle(BaseModel):
    published: bool


ReportStatus = Literal["open", "resolved"]
RequiredShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]


class Feedback(BaseModel):
    book_id: RequiredShortText
    version: RequiredShortText
    entry: str = Field(default="", max_length=96)
    unit_id: str = Field(default="", max_length=256)
    block_id: str = Field(default="", max_length=256)
    selected_text: str = Field(default="", max_length=4000)
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    client_version: str = Field(default="", max_length=96)


class FeedbackStatus(BaseModel):
    status: ReportStatus


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    store = Store(cfg.db_path)

    app = FastAPI(title="Starry Distribution Backend", version="0.1.0", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.store = store

    def require_admin(authorization: Annotated[str | None, Header()] = None) -> None:
        if not cfg.admin_token:
            raise HTTPException(
                status_code=503,
                detail="服务端未配置 STARRY_ADMIN_TOKEN，管理接口已禁用。",
            )
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="缺少管理员 Bearer Token。")
        supplied = authorization[len("Bearer ") :].strip()
        if not hmac.compare_digest(supplied, cfg.admin_token):
            raise HTTPException(status_code=403, detail="管理员 Token 无效。")

    def serve_stored_file(relpath: str, *, download_name: str, media_type: str) -> Response:
        try:
            abs_path = ensure_within(cfg.data_dir, cfg.data_dir / relpath)
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not abs_path.is_file():
            raise HTTPException(status_code=404, detail="文件不存在。")
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "Content-Disposition": f'attachment; filename="{download_name}"',
            "X-Content-Type-Options": "nosniff",
        }
        if cfg.nginx_accel_prefix:
            headers["X-Accel-Redirect"] = f"{cfg.nginx_accel_prefix}/{relpath}"
            return Response(status_code=200, media_type=media_type, headers=headers)
        return FileResponse(abs_path, media_type=media_type, headers=headers)

    # ── Health & Public Pages ─────────────────────────────────────────

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "books": len(store.list_books(only_published=True)),
            "releases": len(store.list_releases(only_published=True)),
        }

    @app.get("/", response_class=HTMLResponse)
    def landing_page() -> HTMLResponse:
        html = (TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/admin", response_class=HTMLResponse)
    def admin_page() -> HTMLResponse:
        html = (TEMPLATES_DIR / "admin.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    # ── Public Catalog & Downloads ────────────────────────────────────

    @app.get("/catalog.json")
    def public_catalog() -> JSONResponse:
        return JSONResponse(
            store.build_public_catalog(),
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/releases/latest.json")
    def latest_release() -> JSONResponse:
        return JSONResponse(
            store.build_latest_release(),
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/packages/{book_id}/{version}/{filename}")
    def download_package(book_id: str, version: str, filename: str) -> Response:
        try:
            b_id = validate_ident(book_id, "教材标识")
            ver = validate_ident(version, "版本号")
            if not filename.endswith(".zip"):
                raise StorageError("仅允许下载 ZIP 文件。")
            stem = validate_ident(filename[:-4], "文件名")
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        clean_name = f"{stem}.zip"
        return serve_stored_file(
            f"packages/{b_id}/{ver}/{clean_name}",
            download_name=f"{b_id}-{ver}-{clean_name}",
            media_type="application/zip",
        )

    @app.get("/releases/{version}/{filename}")
    def download_release(version: str, filename: str) -> Response:
        try:
            ver = validate_ident(version, "版本号")
            clean_name = validate_release_filename(filename)
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return serve_stored_file(
            f"releases/{ver}/{clean_name}",
            download_name=clean_name,
            media_type="application/octet-stream",
        )

    feedback_counts: dict[str, int] = {}
    feedback_window_end = monotonic() + 60
    feedback_lock = Lock()

    async def read_feedback(request: Request) -> Feedback:
        nonlocal feedback_window_end
        address = request.client.host if request.client else "unknown"
        with feedback_lock:
            now = monotonic()
            if now >= feedback_window_end:
                feedback_counts.clear()
                feedback_window_end = now + 60
            count = feedback_counts.get(address, 0)
            if count >= 10:
                raise HTTPException(429, "提交过于频繁，请稍后再试。",
                                    headers={"Retry-After": str(ceil(feedback_window_end - now))})
            feedback_counts[address] = count + 1
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 96 * 1024:
                raise HTTPException(413, "反馈内容过长。")
            body.extend(chunk)
        try:
            return Feedback.model_validate_json(body)
        except ValidationError as exc:
            raise HTTPException(422, "请检查教材、版本与反馈说明，并缩短过长的字段。") from exc

    @app.post("/api/feedback", status_code=201)
    def submit_feedback(payload: Feedback = Depends(read_feedback)) -> dict[str, int]:
        return {"id": store.add_feedback(payload.model_dump())}

    # ── Admin API (Bearer Token Protected) ────────────────────────────

    @app.get("/api/admin/feedback", dependencies=[Depends(require_admin)])
    def admin_feedback(status: ReportStatus | None = None) -> dict[str, object]:
        return {"feedback": store.list_feedback(status)}

    @app.patch("/api/admin/feedback/{report_id}", dependencies=[Depends(require_admin)])
    def admin_set_feedback(report_id: int, payload: FeedbackStatus) -> dict[str, object]:
        feedback = store.set_feedback_status(report_id, payload.status)
        if feedback is None:
            raise HTTPException(404, "找不到指定反馈。")
        return {"feedback": feedback}

    @app.get("/api/admin/overview", dependencies=[Depends(require_admin)])
    def admin_overview() -> dict[str, object]:
        return {
            "books": store.list_books(only_published=False),
            "releases": store.list_releases(only_published=False),
        }

    @app.post("/api/admin/books/upload", dependencies=[Depends(require_admin)])
    async def admin_upload_book(
        book_id: Annotated[str, Form()],
        title: Annotated[str, Form()],
        version: Annotated[str, Form()],
        file: Annotated[UploadFile, File()],
        chapter_id: Annotated[str, Form()] = "",
        chapter_title: Annotated[str, Form()] = "",
        sort_order: Annotated[int, Form()] = 0,
        published: Annotated[bool, Form()] = True,
    ) -> dict[str, object]:
        try:
            b_id = validate_ident(book_id, "教材标识")
            ver = validate_ident(version, "版本号")
            clean_title = title.strip()
            if not clean_title:
                raise StorageError("教材标题不能为空。")
            ch_id = validate_ident(chapter_id, "章节标识") if chapter_id.strip() else ""
            ch_title = chapter_title.strip() or ch_id
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        filename = f"{ch_id}.zip" if ch_id else "all.zip"
        relpath = f"packages/{b_id}/{ver}/{filename}"
        try:
            stored = await save_upload_stream(
                file,
                settings=cfg,
                target_relpath=relpath,
                max_bytes=cfg.max_book_upload_bytes,
                validate_zip=True,
            )
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if ch_id:
            store.upsert_book(book_id=b_id, title=clean_title, version=ver, published=published)
            chapter = store.upsert_chapter(
                book_id=b_id,
                chapter_id=ch_id,
                title=ch_title,
                relpath=stored.relpath,
                sha256=stored.sha256,
                size_bytes=stored.size_bytes,
                sort_order=sort_order,
                published=published,
            )
            return {"book": store.get_book(b_id), "chapter": chapter}

        book = store.upsert_book(
            book_id=b_id,
            title=clean_title,
            version=ver,
            archive_relpath=stored.relpath,
            archive_sha256=stored.sha256,
            archive_size=stored.size_bytes,
            published=published,
        )
        return {"book": book}

    @app.patch("/api/admin/books/{book_id}", dependencies=[Depends(require_admin)])
    def admin_toggle_book(book_id: str, payload: PublishToggle) -> dict[str, object]:
        book = store.set_book_published(book_id, payload.published)
        if book is None:
            raise HTTPException(status_code=404, detail="找不到指定教材。")
        return {"book": book}

    @app.delete("/api/admin/books/{book_id}", dependencies=[Depends(require_admin)])
    def admin_delete_book(book_id: str) -> dict[str, object]:
        removed = store.delete_book(book_id)
        if removed is None:
            raise HTTPException(status_code=404, detail="找不到指定教材。")
        remove_stored_file(cfg, removed.get("archive_relpath"))
        for ch in removed.get("chapters", []):
            remove_stored_file(cfg, ch.get("relpath"))
        return {"deleted": book_id}

    @app.delete(
        "/api/admin/books/{book_id}/chapters/{chapter_id}",
        dependencies=[Depends(require_admin)],
    )
    def admin_delete_chapter(book_id: str, chapter_id: str) -> dict[str, object]:
        removed = store.delete_chapter(book_id, chapter_id)
        if removed is None:
            raise HTTPException(status_code=404, detail="找不到指定章节。")
        remove_stored_file(cfg, removed.get("relpath"))
        return {"deleted": f"{book_id}/{chapter_id}"}

    @app.post("/api/admin/releases/upload", dependencies=[Depends(require_admin)])
    async def admin_upload_release(
        version: Annotated[str, Form()],
        platform: Annotated[str, Form()],
        file: Annotated[UploadFile, File()],
        notes: Annotated[str, Form()] = "",
        published: Annotated[bool, Form()] = True,
    ) -> dict[str, object]:
        try:
            ver = validate_ident(version, "版本号")
            plat = validate_platform(platform)
            clean_name = validate_release_filename(file.filename or "")
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        relpath = f"releases/{ver}/{clean_name}"
        try:
            stored = await save_upload_stream(
                file,
                settings=cfg,
                target_relpath=relpath,
                max_bytes=cfg.max_release_upload_bytes,
                validate_zip=False,
            )
        except StorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        release = store.upsert_release(
            version=ver,
            platform=plat,
            filename=clean_name,
            relpath=stored.relpath,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            notes=notes.strip(),
            published=published,
        )
        return {"release": release}

    @app.patch("/api/admin/releases/{release_id}", dependencies=[Depends(require_admin)])
    def admin_toggle_release(release_id: int, payload: PublishToggle) -> dict[str, object]:
        release = store.set_release_published(release_id, payload.published)
        if release is None:
            raise HTTPException(status_code=404, detail="找不到指定安装包。")
        return {"release": release}

    @app.delete("/api/admin/releases/{release_id}", dependencies=[Depends(require_admin)])
    def admin_delete_release(release_id: int) -> dict[str, object]:
        removed = store.delete_release(release_id)
        if removed is None:
            raise HTTPException(status_code=404, detail="找不到指定安装包。")
        remove_stored_file(cfg, removed.get("relpath"))
        return {"deleted": release_id}

    return app


app = create_app()
