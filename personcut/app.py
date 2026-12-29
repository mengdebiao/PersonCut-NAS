import fcntl
import hashlib
import hmac
import os
import secrets
import shutil
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from . import __version__
from .config import DEFAULTS, MAX_TASK_CONCURRENCY, Config
from .environment import read_runtime_versions
from .manual_cleanup import ManualCleanup
from .paths import StoragePaths, clip_path, writable_directory
from .store import Store
from .targets import Target, normalize_targets
from .worker import Runtime


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cry_confidence: float = Field(default=DEFAULTS["cry_confidence"], ge=0.05, le=0.95)
    cry_min_seconds: float = Field(default=DEFAULTS["cry_min_seconds"], ge=0.5, le=10)
    mode: Literal["smart", "fine"] = DEFAULTS["mode"]
    sample_fps: float = Field(default=DEFAULTS["sample_fps"], ge=0.2, le=2)
    confidence: float = Field(default=DEFAULTS["confidence"], ge=0.05, le=0.95)
    nms_iou: float = Field(default=DEFAULTS["nms_iou"], ge=0.1, le=0.9)
    review_seconds: float = Field(default=DEFAULTS["review_seconds"], ge=0, le=15)
    probe_seconds: float = Field(default=DEFAULTS["probe_seconds"], ge=0, le=120)
    before_seconds: float = Field(default=DEFAULTS["before_seconds"], ge=0, le=30)
    after_seconds: float = Field(default=DEFAULTS["after_seconds"], ge=0.1, le=30)
    merge_seconds: float = Field(default=DEFAULTS["merge_seconds"], ge=0, le=60)
    scan_seconds: int = Field(default=DEFAULTS["scan_seconds"], ge=5, le=3600)
    stable_seconds: int = Field(default=DEFAULTS["stable_seconds"], ge=5, le=3600)
    auto_scan: bool = DEFAULTS["auto_scan"]
    delete_originals: bool = DEFAULTS["delete_originals"]
    cleanup_delay_minutes: int = Field(default=DEFAULTS["cleanup_delay_minutes"], ge=1, le=10080)


class SettingsUpdate(Rules):
    task_concurrency: int = Field(default=DEFAULTS["task_concurrency"], strict=True,
                                  ge=1, le=MAX_TASK_CONCURRENCY)
    confirm_delete_originals: StrictBool = False


class SourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    camera: str = Field(min_length=1, max_length=80)
    path: str = Field(min_length=1, max_length=1024)
    output_path: str = Field(min_length=1, max_length=1024)
    enabled: bool = True
    recursive: bool = True
    rules: Rules | None = None
    targets: list[Target] = Field(default_factory=lambda: ["person"], min_length=1, max_length=30)

    @field_validator("targets")
    @classmethod
    def target_range(cls, value):
        return normalize_targets(value)

    @field_validator("name", "camera", "path")
    @classmethod
    def no_control(cls, value):
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError("不可使用空白或控制字符")
        return value


class QueueInput(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=200)
    mode: Literal["smart", "fine"] | None = None
    force: bool = False


class Control(BaseModel):
    paused: bool


class Login(BaseModel):
    password: str = Field(max_length=1024)


class CleanupPreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_id: str | None = Field(default=None, max_length=80)


class CleanupSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file_ids: list[str] = Field(min_length=1, max_length=2000)
    confirm_delete_originals: StrictBool = False


def create_app(config=None):
    config = config or Config()
    config.data.mkdir(parents=True, exist_ok=True)
    store = Store(config.data / "personcut.db")
    runtime = Runtime(config, store)
    manual_cleanup = ManualCleanup(config, store)
    paths = StoragePaths(config.storage_root)
    runtime_versions = read_runtime_versions()

    def source_view(source):
        result = dict(source)
        for key in ("path", "output_path"):
            try:
                result[key] = paths.display(source[key])
            except ValueError:
                result[key] = ""
                result["error"] = "配置目录已超出当前挂载范围，请重新选择目录"
        return result
    key_path = config.data / "session.key"
    if not key_path.exists():
        fd = os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(secrets.token_bytes(32))
    session_key = key_path.read_bytes()
    attempts = {}
    static = Path(__file__).parent / "static"
    index_html = (static / "index.html").read_text(encoding="utf-8")
    for asset in ("style.css", "ui-polish.css", "app.js"):
        version = hashlib.sha256((static / asset).read_bytes()).hexdigest()[:16]
        index_html = index_html.replace(f'"/assets/{asset}"', f'"/assets/{asset}?v={version}"')

    @asynccontextmanager
    async def lifespan(app):
        lock = open(config.data / "worker.lock", "a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            raise RuntimeError("同一数据目录只能运行一个 PersonCut 进程")
        if config.workers:
            runtime.start()
        try:
            yield
        finally:
            runtime.stop()
            lock.close()

    app = FastAPI(
        title="PersonCut NAS",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.store, app.state.runtime, app.state.config = store, runtime, config

    def authenticated(request):
        if not config.password:
            return True
        token = request.cookies.get("personcut_session", "")
        try:
            expires, signature = token.split(".")
            expected = hmac.new(
                session_key,
                (expires + hashlib.sha256(config.password.encode()).hexdigest()).encode(),
                hashlib.sha256,
            ).hexdigest()
            return int(expires) > time.time() and hmac.compare_digest(signature, expected)
        except (ValueError, TypeError):
            return False

    @app.middleware("http")
    async def security(request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "拒绝跨站操作"}, status_code=403)
        if (
            request.url.path.startswith("/api/")
            and request.url.path not in ("/api/login", "/api/auth")
            and not authenticated(request)
        ):
            return JSONResponse({"detail": "请先登录"}, status_code=401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path in ("/", "/clips", "/settings") or request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": str(exc.args[0])}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(sqlite3.IntegrityError)
    async def duplicate(request, exc):
        return JSONResponse({"detail": "该目录已经添加，或数据存在重复"}, status_code=409)

    @app.get("/health")
    def health():
        alive = all(t.is_alive() for t in runtime.threads) if config.workers else True
        return JSONResponse(
            {"ready": alive and not runtime.worker_error, "version": __version__},
            status_code=200 if alive and not runtime.worker_error else 503,
        )

    @app.get("/api/auth")
    def auth(request: Request):
        return dict(required=bool(config.password), authenticated=authenticated(request))

    @app.post("/api/login")
    def login(body: Login, request: Request):
        ip = request.client.host if request.client else "local"
        now = time.time()
        recent = [t for t in attempts.get(ip, []) if now - t < 60]
        if len(recent) >= 10:
            raise HTTPException(429, "尝试过于频繁，请稍后再试")
        if config.password and not hmac.compare_digest(body.password.encode(), config.password.encode()):
            attempts[ip] = recent + [now]
            raise HTTPException(401, "访问密码不正确")
        attempts.pop(ip, None)
        expires = str(int(now + 7 * 86400))
        signature = hmac.new(
            session_key,
            (expires + hashlib.sha256(config.password.encode()).hexdigest()).encode(),
            hashlib.sha256,
        ).hexdigest()
        response = JSONResponse({"authenticated": True})
        response.set_cookie(
            "personcut_session",
            expires + "." + signature,
            max_age=7 * 86400,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    @app.post("/api/logout")
    def logout():
        response = JSONResponse({"authenticated": False})
        response.delete_cookie("personcut_session")
        return response

    @app.get("/api/status")
    def status():
        disk = shutil.disk_usage(config.storage_root)
        active_tasks = store.list_tasks(status="running")["items"]
        return dict(
            version=__version__,
            paused=store.paused(),
            stats=store.stats(),
            settings=store.settings(),
            manual_cleanup=store.recent_manual_cleanup(),
            defaults=DEFAULTS,
            active=next(iter(active_tasks), None),
            active_tasks=active_tasks,
            sources=[source_view(source) for source in store.sources()],
            storage=dict(host_path=config.storage_host_path or "已挂载目录", root="/"),
            cameras=store.cameras(),
            disk=dict(total=disk.total, free=disk.free),
            scanning=runtime.scanner.lock.locked(),
            models={"yamnet": (config.model_dir / "yamnet.tflite").is_file()} | {
                name: (config.model_dir / (name + ".onnx")).is_file() for name in ("yolox-tiny", "yolox-m")
            },
            runtime=runtime_versions,
            worker_error=runtime.worker_error,
            cleanup_error=runtime.cleanup_error,
        )

    @app.get("/api/settings")
    def settings():
        return store.settings()

    @app.put("/api/settings")
    def save_settings(body: SettingsUpdate):
        if body.delete_originals and not store.settings()["delete_originals"] and not body.confirm_delete_originals:
            raise HTTPException(400, "开启原片清理前必须确认删除风险，请刷新页面后重新开启并确认。")
        result = store.set_settings(body.model_dump(exclude={"confirm_delete_originals"}))
        runtime.wake.set()
        runtime.scan_wake.set()
        return result

    @app.get("/api/sources")
    def sources():
        return [source_view(source) for source in store.sources()]

    def save_source(body, source_id=None):
        source = body.model_dump()
        source["rules"] = body.rules.model_dump(exclude_unset=True) if body.rules else None
        if source_id:
            store.get_source(source_id)
            source["id"] = source_id
        source["path"] = str(paths.resolve(source["path"]))
        source["output_path"] = str(paths.resolve(body.output_path))
        source["path"] = runtime.scanner.validate_source(source)
        writable_directory(source["output_path"])
        result = store.save_source(source, source_id)
        runtime.scan_wake.set()
        return source_view(result)

    @app.post("/api/sources", status_code=201)
    def add_source(body: SourceInput):
        return save_source(body)

    @app.put("/api/sources/{source_id}")
    def update_source(source_id: str, body: SourceInput):
        return save_source(body, source_id)

    @app.delete("/api/sources/{source_id}")
    def delete_source(source_id: str):
        store.archive_source(source_id)
        return {"removed": True}

    @app.get("/api/browse")
    def browse(path: str = "/"):
        directory = paths.resolve(path)
        display = paths.display
        if not directory.is_dir():
            raise ValueError("目录不存在或不可读")
        try:
            entries = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
            children = [
                dict(name=p.name, path=display(p), directory=p.is_dir())
                for p in entries[:500]
                if not p.is_symlink() and not p.name.startswith(".")
            ]
        except OSError:
            raise ValueError("没有读取目录的权限")
        parent = (
            display(directory.parent)
            if any(root.resolve() in directory.parents for root in config.roots)
            else None
        )
        return dict(path=display(directory), parent=parent, items=children, truncated=len(entries) > 500)

    @app.post("/api/scan")
    def scan():
        result = runtime.scanner.scan()
        runtime.wake.set()
        runtime.duration_wake.set()
        return result

    @app.get("/api/files")
    def files(
        source_id: str | None = None,
        q: str = Query("", max_length=200),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        return store.list_files(source_id, q, limit, offset)

    @app.post('/api/original-cleanup/preview')
    def cleanup_preview(body: CleanupPreview):
        return manual_cleanup.preview(body.source_id)

    @app.get('/api/original-cleanup/{batch_id}')
    def cleanup_batch(batch_id: str):
        return store.get_manual_cleanup(batch_id)

    @app.post('/api/original-cleanup/{batch_id}/confirm')
    def cleanup_confirm(batch_id: str, body: CleanupSelection):
        if body.confirm_delete_originals is not True:
            raise ValueError('必须确认永久删除原片的风险')
        return store.confirm_manual_cleanup(batch_id, body.file_ids)

    @app.post('/api/original-cleanup/{batch_id}/cancel')
    def cleanup_cancel(batch_id: str):
        return store.cancel_manual_cleanup(batch_id)

    @app.post("/api/queue")
    def queue(body: QueueInput):
        results = []
        settings = store.settings()
        for file_id in dict.fromkeys(body.file_ids):
            try:
                f = store.get_file(file_id)
                rules = settings | (store.get_source(f["source_id"])["rules"] or {})
                if body.mode:
                    rules["mode"] = body.mode
                if (
                    time.time() - f["stable_since"] < settings["stable_seconds"]
                    or time.time() - f["mtime_ns"] / 1e9 < settings["stable_seconds"]
                ):
                    raise ValueError("录像还在稳定等待期，请稍后入队")
                task = store.enqueue(file_id, body.force, rules)
                results.append(dict(file_id=file_id, task_id=task["id"] if task else None, error=None))
            except (ValueError, KeyError) as exc:
                results.append(dict(file_id=file_id, task_id=None, error=str(exc)))
        runtime.wake.set()
        return dict(items=results)

    @app.get("/api/tasks")
    def tasks(status: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        return store.list_tasks(status, limit, offset)

    @app.get("/api/tasks/{task_id}")
    def task(task_id: str):
        return store.get_task(task_id)

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel(task_id: str):
        return store.cancel_task(task_id)

    @app.post("/api/tasks/{task_id}/retry")
    def retry(task_id: str):
        result = store.retry_task(task_id)
        runtime.wake.set()
        return result

    @app.post("/api/control")
    def control(body: Control):
        store.set_paused(body.paused)
        runtime.wake.set()
        runtime.duration_wake.set()
        return dict(paused=store.paused())

    @app.get("/api/events")
    def events(limit: int = Query(50, ge=1, le=200)):
        return store.events(limit)

    @app.get("/api/clips")
    def clips(
        day: date | None = None,
        camera: str | None = None,
        q: str = Query("", max_length=200),
        limit: int = Query(30, ge=1, le=200),
        offset: int = Query(0, ge=0),
        order: Literal["asc", "desc"] = "desc",
        target: Target | None = None,
    ):
        return store.list_clips(day.isoformat() if day else None, camera, q, limit, offset, order, target)

    @app.get("/api/clips/{clip_id}/navigation")
    def clip_navigation(
        clip_id: str,
        day: date | None = None,
        camera: str | None = None,
        q: str = Query("", max_length=200),
        order: Literal["asc", "desc"] = "desc",
        target: Target | None = None,
    ):
        return store.clip_navigation(clip_id, day.isoformat() if day else None, camera, q, order, target)

    def clip_file(clip_id, thumbnail=False, download=False):
        clip = store.get_clip(clip_id, include_inactive=True)
        try:
            path = clip_path(config, clip, thumbnail)
        except ValueError:
            raise HTTPException(404, "导出路径已变化或超出映射范围") from None
        if not path.is_file():
            raise HTTPException(404, "导出文件已离线或不存在")
        return FileResponse(
            path,
            media_type="image/jpeg" if thumbnail else "video/mp4",
            filename=clip["name"] if download else None,
            content_disposition_type="attachment" if download else "inline",
        )

    @app.get("/api/clips/{clip_id}/video")
    def video(clip_id: str):
        return clip_file(clip_id)

    @app.get("/api/clips/{clip_id}/thumbnail")
    def thumbnail(clip_id: str):
        return clip_file(clip_id, thumbnail=True)

    @app.get("/api/clips/{clip_id}/download")
    def download(clip_id: str):
        return clip_file(clip_id, download=True)

    app.mount("/assets", StaticFiles(directory=static), name="assets")

    @app.get("/")
    @app.get("/clips")
    @app.get("/settings")
    def index():
        return HTMLResponse(index_html)

    return app
