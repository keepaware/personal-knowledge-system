"""Same-origin browser interface for the local archive."""

from contextlib import asynccontextmanager
import io
import os
from pathlib import Path
import zipfile

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .backup import BackupError, create_backup
from .importer import MAX_UPLOAD_BYTES, import_file, resume_import
from .store import Store


PROJECT = Path(__file__).resolve().parent.parent
FRONTEND = PROJECT / "frontend" / "dist"
DEMO = PROJECT / "fixtures" / "demo"
INLINE_MIME = {
    "image/jpeg", "image/png", "image/gif", "image/webp",
    "video/mp4", "video/webm", "audio/mpeg", "audio/wav",
}


def create_app(data_directory: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        root = data_directory or Path(os.environ.get("PKS_DATA_DIR", PROJECT / "data"))
        application.state.store = Store(root)
        yield

    application = FastAPI(
        title="个人知识库", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    application.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"]
    )

    @application.middleware("http")
    async def local_only(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "请在知识库页面内操作。"}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
            if origin is not None and origin != expected:
                return JSONResponse({"detail": "请在知识库页面内操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; media-src 'self'; "
            "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @application.get("/api/health")
    def health():
        return {"status": "ok", "service": "personal-knowledge-system"}

    @application.get("/api/stats")
    def stats(request: Request):
        return request.app.state.store.stats()

    @application.get("/api/notes")
    def notes(
        request: Request,
        q: str = Query("", max_length=250),
        album: str | None = Query(None, pattern=r"^(?:[0-9]+|unfiled|unknown)$", max_length=18),
        kind: str | None = None,
        status: str | None = None,
        batch: int | None = None,
        page: int = Query(1, ge=1),
        limit: int = Query(30, ge=1, le=100),
    ):
        return request.app.state.store.list_notes(q, album, kind, status, batch, page, limit)

    @application.get("/api/notes/{note_id}")
    def note(note_id: int, request: Request):
        result = request.app.state.store.get_note(note_id)
        if result is None:
            raise HTTPException(404, "找不到这篇笔记。")
        return result

    @application.get("/api/albums")
    def albums(request: Request):
        return request.app.state.store.list_albums()

    @application.get("/api/batches")
    def batches(request: Request):
        return request.app.state.store.list_batches()

    @application.get("/api/batches/{batch_id}")
    def batch(batch_id: int, request: Request):
        result = request.app.state.store.get_batch(batch_id)
        if result is None:
            raise HTTPException(404, "找不到这个导入批次。")
        return result

    @application.post("/api/batches/{batch_id}/resume")
    def resume(batch_id: int, request: Request):
        try:
            return resume_import(request.app.state.store, batch_id)
        except KeyError as exc:
            raise HTTPException(404, "找不到这个导入批次。") from exc

    @application.post("/api/import")
    async def upload(request: Request, filename: str = Query(..., min_length=1, max_length=255)):
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
        if media_type != "application/octet-stream":
            raise HTTPException(415, "请从导入页面选择文件。")
        if filename in {".", ".."} or any(char in filename for char in "/\\\x00"):
            raise HTTPException(400, "文件名无效。")
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "单个导入文件超出大小限制，请分批导入。")
            payload.extend(chunk)
        try:
            return await run_in_threadpool(import_file, request.app.state.store, filename, bytes(payload))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, "无法写入本地归档，请检查磁盘空间和文件权限。") from exc

    @application.post("/api/demo")
    def demo(request: Request):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(DEMO.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(DEMO).as_posix())
        return import_file(request.app.state.store, "模拟收藏.zip", payload.getvalue())

    @application.get("/api/assets/{digest}")
    def asset(digest: str, request: Request):
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise HTTPException(404, "找不到这个文件。")
        store = request.app.state.store
        record = store.get_asset(digest)
        path = store.blob_path(digest)
        if record is None or not path.is_file():
            raise HTTPException(404, "找不到这个文件。")
        mime = record["mime"]
        if mime in INLINE_MIME:
            return FileResponse(path, media_type=mime)
        return FileResponse(path, filename=record["name"], media_type="application/octet-stream")

    @application.get("/api/backup")
    def backup(request: Request):
        try:
            path = create_backup(request.app.state.store)
        except (BackupError, OSError) as exc:
            raise HTTPException(500, "备份未完成。请检查本机磁盘空间和归档完整性，再重试。") from exc
        return FileResponse(
            path,
            filename="personal-knowledge-backup.zip",
            media_type="application/zip",
            background=BackgroundTask(path.unlink, missing_ok=True),
        )

    if FRONTEND.is_dir():
        application.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")

    @application.get("/", include_in_schema=False)
    def frontend_missing():
        raise HTTPException(503, "网页尚未构建，请按 README 安装和构建前端。")

    return application


app = create_app()
