from __future__ import annotations

import hmac
import json
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .. import ratelimit
from ..audit import audit
from ..db import system_session, tenant_session
from ..deps import Principal, ensure_workspace, need, principal, workspace_id_q
from ..models import Integration, ProcessedWebhook, Secret, SyncJob
from ..secrets_store import load_secret, store_secret
from ..security import hmac_hex
from ..services.sync import PULL_PROVIDERS, ingest_records
from ..workers.queue import enqueue
from .serializers import integration_json, sync_job_json

router = APIRouter(prefix="/integrations", tags=["integrations"])
KINDS = {"feedback", "support_tickets", "analytics", "engineering", "market"}
PROVIDER_KINDS = {
    "seed": KINDS, "csv": {"feedback", "support_tickets"}, "webhook": {"feedback", "support_tickets", "analytics", "engineering"},
    "intercom": {"feedback", "support_tickets"}, "posthog": {"analytics"}, "linear": {"engineering"}, "jira": {"engineering"}, "internal": {"engineering"},
}
MAX_WEBHOOK_BYTES = 1_000_000


class IntegrationIn(BaseModel):
    workspace_id: uuid.UUID
    provider: str
    kind: str
    config: dict = {}
    credentials: dict | None = None


@router.get("")
async def list_integrations(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function")) -> list[dict]:
    rows = (await p.session.execute(select(Integration).where(Integration.workspace_id == ws_id).order_by(Integration.created_at))).scalars()
    return [integration_json(i) for i in rows]


@router.post("")
async def create_integration(body: IntegrationIn, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    ws_id = await ensure_workspace(p, body.workspace_id)
    if body.provider not in PROVIDER_KINDS:
        raise HTTPException(422, f"unknown provider; choose one of {sorted(PROVIDER_KINDS)}")
    if body.kind not in PROVIDER_KINDS[body.provider]:
        raise HTTPException(422, f"provider '{body.provider}' supports kinds {sorted(PROVIDER_KINDS[body.provider])}")
    cfg = {k: v for k, v in (body.config or {}).items() if not k.startswith("_")}
    integ = Integration(organization_id=p.org_id, workspace_id=ws_id, provider=body.provider, kind=body.kind, config=cfg)
    if body.credentials:
        integ.credentials_ref = await store_secret(p.session, p.org_id, body.credentials)
    out = None
    if body.provider == "webhook":
        out = "whsec_" + secrets.token_urlsafe(32)
        integ.webhook_secret_ref = await store_secret(p.session, p.org_id, {"secret": out})
    p.session.add(integ)
    await p.session.flush()
    await audit(p.session, p.org_id, "integration.created", actor_type="user", actor_id=p.user_id, target_type="integration", target_id=integ.id, workspace_id=ws_id,
                details={"provider": body.provider, "kind": body.kind, "has_credentials": bool(body.credentials)})
    res = integration_json(integ)
    if out:
        res["webhook_secret"] = out  # shown exactly once
        res["webhook_url"] = f"/api/v1/integrations/{integ.id}/webhook"
    return res


async def _get(p: Principal, integration_id: uuid.UUID) -> Integration:
    i = await p.session.get(Integration, integration_id)
    if i is None:
        raise HTTPException(404, "integration not found")
    return i


@router.post("/{integration_id}/sync")
async def sync(integration_id: uuid.UUID, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    i = await _get(p, integration_id)
    if i.provider not in PULL_PROVIDERS:
        raise HTTPException(409, f"'{i.provider}' integrations are push-based (webhook/CSV); there is nothing to pull")
    running = (await p.session.execute(select(SyncJob.id).where(SyncJob.integration_id == i.id, SyncJob.status.in_(["queued", "running"])).limit(1))).first()
    if running:
        raise HTTPException(409, "a sync is already queued or running for this integration")
    job = SyncJob(organization_id=p.org_id, integration_id=i.id, status="queued", stats={})
    p.session.add(job)
    await p.session.flush()
    await enqueue(p.session, p.org_id, "sync_integration", {"sync_job_id": str(job.id), "integration_id": str(i.id)}, dedupe_key=f"sync:{job.id}")
    await audit(p.session, p.org_id, "integration.sync_requested", actor_type="user", actor_id=p.user_id, target_type="integration", target_id=i.id, workspace_id=i.workspace_id)
    return sync_job_json(job)


@router.get("/{integration_id}/sync-jobs")
async def sync_jobs(integration_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> list[dict]:
    await _get(p, integration_id)
    rows = (await p.session.execute(select(SyncJob).where(SyncJob.integration_id == integration_id).order_by(SyncJob.created_at.desc()).limit(20))).scalars()
    return [sync_job_json(j) for j in rows]


@router.delete("/{integration_id}")
async def delete_integration(integration_id: uuid.UUID, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    i = await _get(p, integration_id)
    refs = [r for r in (i.credentials_ref, i.webhook_secret_ref) if r]
    await audit(p.session, p.org_id, "integration.deleted", actor_type="user", actor_id=p.user_id, target_type="integration", target_id=i.id, workspace_id=i.workspace_id, details={"provider": i.provider})
    await p.session.delete(i)
    if refs:
        await p.session.flush()
        await p.session.execute(delete(Secret).where(Secret.id.in_(refs)))
    return {"ok": True}


@router.post("/{integration_id}/webhook")
async def webhook(integration_id: uuid.UUID, request: Request) -> dict:
    """Public endpoint authenticated by HMAC-SHA256 over the raw body. Deliveries are deduplicated by X-Delivery-Id."""
    if not await ratelimit.allow(f"wh:{integration_id}", limit=600):
        raise HTTPException(429, "rate limit exceeded")
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(413, "payload too large")
    delivery = request.headers.get("x-delivery-id", "").strip()
    if not delivery or len(delivery) > 200:
        raise HTTPException(400, "X-Delivery-Id header is required")
    sig = request.headers.get("x-signature", "")
    async with system_session() as db:  # tenant unknown until the integration row is found; used only for this lookup
        integ = await db.get(Integration, integration_id)
        secret = (await load_secret(db, integ.webhook_secret_ref)).get("secret") if integ and integ.webhook_secret_ref else None
        org_id, ws_id = (integ.organization_id, integ.workspace_id) if integ else (None, None)
    expected = "sha256=" + hmac_hex(secret or "invalid", body)
    if not integ or not secret or integ.provider != "webhook" or integ.status == "disabled" or not hmac.compare_digest(sig, expected):
        raise HTTPException(401, "invalid signature")  # same response for unknown id / bad signature: no integration enumeration
    try:
        data = json.loads(body)
    except ValueError as e:
        raise HTTPException(422, "body must be JSON") from e
    records = data.get("records") if isinstance(data, dict) and isinstance(data.get("records"), list) else [data]
    if not all(isinstance(r, dict) for r in records) or len(records) > 1000:
        raise HTTPException(422, "body must be a JSON object or {records: [... up to 1000 objects]}")
    async with tenant_session(org_id) as db:
        fresh = (await db.execute(pg_insert(ProcessedWebhook).values(organization_id=org_id, integration_id=integration_id, delivery_id=delivery)
                                  .on_conflict_do_nothing().returning(ProcessedWebhook.id))).scalar_one_or_none()
        if fresh is None:
            return {"status": "duplicate", "ingested": 0}
        integ = await db.get(Integration, integration_id)
        st = await ingest_records(db, org_id, ws_id, integ, records)
        await audit(db, org_id, "webhook.received", actor_type="system", actor_id=f"integration:{integration_id}", target_type="integration", target_id=integration_id, workspace_id=ws_id, details=st.as_dict())
        return {"status": "ok", **st.as_dict()}
