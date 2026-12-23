"""Durable job queue on PostgreSQL (`jobs` table, SELECT ... FOR UPDATE SKIP LOCKED).

At-least-once delivery with bounded retries and exponential backoff. Handlers are written to be idempotent
(investigations resume from their LangGraph checkpoint, approval execution is guarded by `executed_at`)."""
from __future__ import annotations

import asyncio
import logging
import socket
import uuid
from datetime import timedelta
from typing import Any, Awaitable, Callable

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..db import system_session
from ..models import Job
from ..utils import utcnow

log = logging.getLogger(__name__)
STALE_LOCK = timedelta(minutes=10)
Handler = Callable[[uuid.UUID, dict], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}
ON_DEAD: dict[str, Handler] = {}
MAX_ATTEMPTS = {"run_investigation": 2, "draft_experiment": 2, "eval_run": 1}


def handler(kind: str, on_dead: Handler | None = None):
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        if on_dead:
            ON_DEAD[kind] = on_dead
        return fn

    return deco


async def enqueue(session: AsyncSession, org_id: uuid.UUID, kind: str, payload: dict[str, Any], *, dedupe_key: str | None = None, delay_s: float = 0) -> uuid.UUID | None:
    """Insert a job in the caller's transaction (so a rolled-back request enqueues nothing). Returns None when deduped."""
    stmt = (pg_insert(Job).values(organization_id=org_id, kind=kind, payload=payload, dedupe_key=dedupe_key, status="queued",
                                  max_attempts=MAX_ATTEMPTS.get(kind, settings.job_max_attempts), run_at=utcnow() + timedelta(seconds=delay_s))
            .on_conflict_do_nothing(index_elements=["dedupe_key"]).returning(Job.id))
    return (await session.execute(stmt)).scalar_one_or_none()


WORKER_ID = f"{socket.gethostname()}:{uuid.uuid4().hex[:6]}"


async def claim() -> Job | None:
    async with system_session() as s:
        await s.execute(update(Job).where(Job.status == "running", Job.locked_at < utcnow() - STALE_LOCK).values(status="queued", locked_by=None))  # crashed worker
        job = (await s.execute(select(Job).where(Job.status == "queued", Job.run_at <= utcnow()).order_by(Job.run_at).limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
        if job is None:
            return None
        job.status, job.attempts, job.locked_at, job.locked_by = "running", job.attempts + 1, utcnow(), WORKER_ID
        await s.flush()
        s.expunge(job)
        return job


async def _finish(job_id: uuid.UUID, *, ok: bool, error: str | None, attempts: int, max_attempts: int) -> str:
    async with system_session() as s:
        j = await s.get(Job, job_id)
        if ok:
            j.status, j.finished_at, j.last_error = "succeeded", utcnow(), None
        elif attempts >= max_attempts:
            j.status, j.finished_at, j.last_error = "dead", utcnow(), error
        else:
            j.status, j.last_error, j.locked_at, j.locked_by = "queued", error, None, None
            j.run_at = utcnow() + timedelta(seconds=min(60, 2 ** attempts * 2))
        return j.status


async def run_one(job: Job) -> bool:
    fn = HANDLERS.get(job.kind)
    err: str | None = None
    if fn is None:
        err = f"no handler for job kind '{job.kind}'"
    else:
        try:
            await fn(job.organization_id, job.payload)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {str(e)[:500]}"
            log.warning("job %s (%s) attempt %s failed: %s", job.id, job.kind, job.attempts, err)
    status = await _finish(job.id, ok=err is None, error=err, attempts=job.attempts, max_attempts=job.max_attempts if fn else 0)
    if status == "dead" and job.kind in ON_DEAD:
        try:
            await ON_DEAD[job.kind](job.organization_id, {**job.payload, "_error": err})
        except Exception:  # noqa: BLE001
            log.exception("on_dead hook failed for %s", job.kind)
    return err is None


async def worker_loop(stop: asyncio.Event, concurrency: int = 2) -> None:
    log.info("worker %s started (concurrency=%s)", WORKER_ID, concurrency)
    sem = asyncio.Semaphore(concurrency)
    tasks: set[asyncio.Task] = set()

    async def _run(job: Job) -> None:
        try:
            await run_one(job)
        finally:
            sem.release()

    while not stop.is_set():
        await sem.acquire()
        try:
            job = await claim()
        except Exception:  # noqa: BLE001 - DB hiccup must not kill the loop
            log.exception("claim failed")
            job = None
        if job is None:
            sem.release()
            try:
                await asyncio.wait_for(stop.wait(), settings.queue_poll_seconds)
            except asyncio.TimeoutError:
                pass
            continue
        t = asyncio.create_task(_run(job))
        tasks.add(t)
        t.add_done_callback(tasks.discard)
    if tasks:
        await asyncio.wait(tasks, timeout=30)
    log.info("worker %s stopped", WORKER_ID)


async def drain(max_jobs: int = 100) -> int:
    """Run queued jobs inline until none are due (used by tests and `make seed`)."""
    n = 0
    while n < max_jobs and (job := await claim()):
        await run_one(job)
        n += 1
    return n
