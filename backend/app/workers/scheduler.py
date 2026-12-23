"""Periodic maintenance: approval expiry, evidence staleness, scheduled syncs and retention purge."""
from __future__ import annotations

import asyncio
import logging
import time

from sqlalchemy import select

from ..db import system_session
from ..models import Integration, SyncJob, Workspace
from ..services import approvals, ingestion
from ..services.sync import PULL_PROVIDERS
from ..services.workspace_settings import merged
from .queue import enqueue

log = logging.getLogger(__name__)
_last: dict[str, float] = {}


def _due(name: str, every_s: float) -> bool:
    now = time.time()
    if now - _last.get(name, 0) >= every_s:
        _last[name] = now
        return True
    return False


async def tick() -> None:
    if _due("approvals", 60):
        async with system_session() as s:
            n = await approvals.expire_stale(s)
            if n:
                log.info("expired %s stale approvals", n)
    if _due("staleness", 3600):
        async with system_session() as s:
            for ws_id, org_id in (await s.execute(select(Workspace.id, Workspace.organization_id))).all():
                await ingestion.refresh_staleness(s, ws_id)
    if _due("purge", 86400):
        async with system_session() as s:
            for ws in (await s.execute(select(Workspace))).scalars():
                days = int(merged(ws.settings)["retention_days"])
                out = await ingestion.purge_expired(s, ws.organization_id, ws.id, days)
                if any(out.values()):
                    log.info("retention purge ws=%s %s", ws.id, out)
    if _due("syncs", 60):
        bucket = int(time.time() // 60)
        async with system_session() as s:
            for i in (await s.execute(select(Integration).where(Integration.status != "disabled"))).scalars():
                mins = (i.config or {}).get("sync_interval_minutes")
                if i.provider not in PULL_PROVIDERS or i.provider == "seed" or not mins:
                    continue
                if bucket % max(1, int(mins)) != 0:
                    continue
                job = SyncJob(organization_id=i.organization_id, integration_id=i.id, status="queued", stats={})
                s.add(job)
                await s.flush()
                await enqueue(s, i.organization_id, "sync_integration", {"sync_job_id": str(job.id), "integration_id": str(i.id)}, dedupe_key=f"sync:{i.id}:{bucket}")


async def scheduler_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await tick()
        except Exception:  # noqa: BLE001
            log.exception("scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), 15)
        except asyncio.TimeoutError:
            pass
