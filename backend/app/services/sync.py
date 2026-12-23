"""Integration sync: route records to the right ingestion function and run pull-based syncs."""
from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import audit
from ..db import tenant_session
from ..models import Integration, SyncJob
from ..secrets_store import load_secret
from ..utils import utcnow
from . import connectors, ingestion

log = logging.getLogger(__name__)
PULL_PROVIDERS = set(connectors.FETCHERS) | {"seed"}
KIND_SOURCE = {"feedback": "feedback", "support_tickets": "support_ticket"}


async def ingest_records(session: AsyncSession, org_id, ws_id, integration: Integration, records: list[dict], target: str | None = None) -> ingestion.IngestStats:
    target = target or {"feedback": "signals", "support_tickets": "signals", "analytics": "events", "engineering": "eng", "market": "market"}.get(integration.kind)
    if target == "signals":
        return await ingestion.ingest_signals(session, org_id, ws_id, KIND_SOURCE.get(integration.kind, "feedback"), records, integration.id)
    if target == "events":
        return await ingestion.ingest_events(session, org_id, ws_id, records, integration.id)
    if target == "eng":
        return await ingestion.ingest_eng_items(session, org_id, ws_id, records, integration.id)
    if target == "market":
        return await ingestion.ingest_market(session, org_id, ws_id, records)
    raise ValueError(f"integration kind '{integration.kind}' cannot ingest records")


async def run_sync(org_id: uuid.UUID, payload: dict) -> None:
    job_id, integration_id = uuid.UUID(payload["sync_job_id"]), uuid.UUID(payload["integration_id"])
    async with tenant_session(org_id) as s:
        job = await s.get(SyncJob, job_id)
        integ = await s.get(Integration, integration_id)
        if job is None or integ is None:
            return
        if job.status in {"succeeded", "failed"}:
            return
        job.status, job.started_at = "running", utcnow()
        provider, cfg, ws_id = integ.provider, dict(integ.config or {}), integ.workspace_id
        creds = await load_secret(s, integ.credentials_ref)
        prev_cursor = (cfg.get("_cursor") or None)
    stats: dict = {}
    err: str | None = None
    new_cursor = prev_cursor
    try:
        async with tenant_session(org_id) as s:
            integ = await s.get(Integration, integration_id)
            if provider == "seed":
                from ..seed.loader import load_demo_data
                counts = await load_demo_data(s, org_id, ws_id)
                stats = {"fetched": sum(counts.values()), "ingested": sum(counts.values()), "duplicates": 0, "dead_lettered": 0}
            elif provider in connectors.FETCHERS:
                res = await connectors.fetch(provider, cfg, creds, prev_cursor)
                st = await ingest_records(s, org_id, ws_id, integ, res.records, res.target)
                stats, new_cursor = st.as_dict(), res.cursor or prev_cursor
            else:
                raise ValueError(f"provider '{provider}' is push-based (use the webhook or CSV import); nothing to pull")
    except Exception as e:  # noqa: BLE001 - recorded on the SyncJob; sync failures are not retried blindly
        err = f"{type(e).__name__}: {str(e)[:400]}"
        log.warning("sync %s failed: %s", job_id, err)
    async with tenant_session(org_id) as s:
        job = await s.get(SyncJob, job_id)
        integ = await s.get(Integration, integration_id)
        job.finished_at, job.stats, job.error = utcnow(), stats, err
        job.status = "failed" if err else "succeeded"
        job.cursor = new_cursor
        if integ:
            integ.status = "error" if err else "active"
            if not err:
                integ.last_synced_at = utcnow()
                integ.config = {**(integ.config or {}), "_cursor": new_cursor} if new_cursor else integ.config
            await audit(s, org_id, "integration.synced" if not err else "integration.sync_failed", actor_type="system", target_type="integration",
                        target_id=integration_id, workspace_id=ws_id, details={"stats": stats, "error": err})
