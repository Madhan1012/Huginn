"""FastAPI application factory (127.0.0.1 loopback, Milestone 2.1).

Security: Host must be loopback/testserver; mutating requests must carry
`X-Huginn-Request: 1` (external sites cannot set custom headers without a
CORS preflight, which we never approve) and any Origin present must match
the Host. Assets are served only via traversal-safe resolution.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from huginn.core.config import WorkspacePaths
from huginn.server.routes import assets, doc, events, files, handoff, scratchpads
from huginn.server.routes import state as state_routes
from huginn.server.routes import tasks as tasks_routes
from huginn.server.sse import SSEBroadcaster
from huginn.server.state import HuginnState

_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def _host_ok(host_header: str) -> bool:
    host = urlparse(f"//{host_header}").hostname or ""
    allowed = {h.strip("[]") for h in _ALLOWED_HOSTS}
    return host.lower() in allowed or host_header.split(":")[0] in _ALLOWED_HOSTS


def create_app(paths: WorkspacePaths, *, start_watcher: bool = True) -> FastAPI:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if start_watcher:
            import asyncio

            from huginn.server.watcher import run_watcher

            task = asyncio.create_task(run_watcher(huginn_state, broadcaster))
            app.state.watcher_task = task
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except Exception:
                    pass

    app = FastAPI(title="Huginn Web Studio", version="0.1.0", lifespan=lifespan)
    huginn_state = HuginnState(paths=paths)
    broadcaster = SSEBroadcaster()
    huginn_state.broadcaster = broadcaster
    app.state.huginn = huginn_state
    app.state.broadcaster = broadcaster

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = request.headers.get("host", "")
        if not _host_ok(host):
            return JSONResponse(status_code=403, content={"detail": "host not allowed"})
        if request.method in _MUTATING:
            origin = request.headers.get("origin")
            if origin:
                origin_host = urlparse(origin).netloc
                if origin_host != host:
                    return JSONResponse(status_code=403, content={"detail": "origin mismatch"})
            if request.headers.get("x-huginn-request") != "1":
                return JSONResponse(
                    status_code=403,
                    content={"detail": "missing X-Huginn-Request header (CSRF guard)"},
                )
        return await call_next(request)

    for module in (
        state_routes, tasks_routes, files, doc, scratchpads, assets, handoff, events,
    ):
        app.include_router(module.router)

    static_dir = Path(__file__).parent.parent / "web" / "static"
    index = static_dir / "index.html"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    def root():
        if index.is_file():
            return FileResponse(index)
        return {
            "service": "huginn-web-studio",
            "status": "frontend bundle missing - run `npm run build` in frontend/",
            "endpoints": "/docs",
        }

    return app
