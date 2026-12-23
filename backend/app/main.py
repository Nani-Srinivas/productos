from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import observability, ratelimit
from .agents import checkpointer
from .config import settings
from .db import dispose, ping
from .routers import approvals, auth, evaluation, experiments, governance, integrations, investigations, opportunities, signals, workspaces

log = logging.getLogger("productos")


@asynccontextmanager
async def lifespan(app: FastAPI):
    observability.configure()
    await checkpointer.init()
    stop = asyncio.Event()
    tasks: list[asyncio.Task] = []
    if settings.run_worker_in_api:
        from .workers import handlers  # noqa: F401  (registers job handlers)
        from .workers.queue import worker_loop
        from .workers.scheduler import scheduler_loop

        tasks = [asyncio.create_task(worker_loop(stop)), asyncio.create_task(scheduler_loop(stop))]
        log.info("in-process worker enabled (set RUN_WORKER_IN_API=false when running a dedicated worker)")
    yield
    stop.set()
    if tasks:
        await asyncio.wait(tasks, timeout=35)
    await checkpointer.close()
    await dispose()


app = FastAPI(title="ProductOS API", version="1.0.0", lifespan=lifespan, docs_url=None if settings.is_production else "/docs", redoc_url=None, openapi_url=None if settings.is_production else "/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_list, allow_credentials=False, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type"], max_age=600)


@app.middleware("http")
async def guard(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    path = request.url.path
    if request.method != "OPTIONS" and path.startswith("/api/v1") and "/webhook" not in path and not path.endswith("/health"):
        auth_h = request.headers.get("authorization")
        key = "u:" + hashlib.sha256(auth_h.encode()).hexdigest()[:20] if auth_h else "ip:" + (request.client.host if request.client else "unknown")
        if not await ratelimit.allow(key):
            return JSONResponse({"detail": "rate limit exceeded"}, status_code=429, headers={"Retry-After": "30", "X-Request-ID": rid})
    try:
        resp = await call_next(request)
    except Exception:  # noqa: BLE001
        log.exception("unhandled error rid=%s %s %s", rid, request.method, path)
        resp = JSONResponse({"detail": "internal server error", "request_id": rid}, status_code=500)
    resp.headers["X-Request-ID"] = rid
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


API = "/api/v1"
for r in (auth.router, workspaces.router, signals.router, integrations.router, investigations.router, opportunities.router, experiments.router,
          approvals.router, governance.router, evaluation.evaluation, evaluation.metrics_router):
    app.include_router(r, prefix=API)


@app.get(f"{API}/health", tags=["health"])
async def health() -> dict:
    return {"status": "ok"}


@app.get(f"{API}/health/ready", tags=["health"])
async def ready() -> JSONResponse:
    ok = await ping()
    return JSONResponse({"status": "ok" if ok else "degraded", "database": ok}, status_code=200 if ok else 503)


if settings.otel_exporter_otlp_endpoint:  # pragma: no cover
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
    except ImportError:
        pass
