from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Integration, Workspace
from ..services import ingestion
from ..services.workspace_settings import DEFAULTS, merged
from .dataset import generate


async def _ensure_integration(session: AsyncSession, org_id, ws_id, kind: str, provider: str = "seed") -> Integration:
    row = (await session.execute(select(Integration).where(Integration.workspace_id == ws_id, Integration.kind == kind, Integration.provider == provider).order_by(Integration.created_at))).scalars().first()
    if row:
        return row
    row = Integration(organization_id=org_id, workspace_id=ws_id, provider=provider, kind=kind, config={"note": "fictional demo data"})
    session.add(row)
    await session.flush()
    return row


async def load_demo_data(session: AsyncSession, org_id: uuid.UUID, ws_id: uuid.UUID, seed: int = 42) -> dict[str, int]:
    """Idempotent: re-running upserts the same records (source ids are stable)."""
    data = generate(seed)
    ws = await session.get(Workspace, ws_id)
    ws.settings = merged({**DEFAULTS, **(ws.settings or {})})

    fb_i = await _ensure_integration(session, org_id, ws_id, "feedback")
    tk_i = await _ensure_integration(session, org_id, ws_id, "support_tickets")
    an_i = await _ensure_integration(session, org_id, ws_id, "analytics")
    en_i = await _ensure_integration(session, org_id, ws_id, "engineering")
    mk_i = await _ensure_integration(session, org_id, ws_id, "market")

    await ingestion.ingest_customers(session, org_id, ws_id, data["customers"])
    s1 = await ingestion.ingest_signals(session, org_id, ws_id, "feedback", data["feedback"], fb_i.id)
    s2 = await ingestion.ingest_signals(session, org_id, ws_id, "support_ticket", data["tickets"], tk_i.id)
    s3 = await ingestion.ingest_events(session, org_id, ws_id, data["events"], an_i.id)
    s4 = await ingestion.ingest_eng_items(session, org_id, ws_id, data["eng"], en_i.id)
    existing_market = (await session.execute(select(Workspace.id).where(Workspace.id == ws_id))).scalar_one()
    from ..models import MarketSource
    has_market = (await session.execute(select(MarketSource.id).where(MarketSource.workspace_id == existing_market).limit(1))).first()
    s5 = await ingestion.ingest_market(session, org_id, ws_id, data["market"]) if not has_market else None

    from ..utils import utcnow
    for i in (fb_i, tk_i, an_i, en_i, mk_i):
        i.last_synced_at = utcnow()
    return {
        "customers": len(data["customers"]),
        "feedback": s1.ingested + s1.duplicates + s1.updated,
        "tickets": s2.ingested + s2.duplicates + s2.updated,
        "events": s3.ingested,
        "issues": s4.ingested,
        "market_sources": s5.ingested if s5 else len(data["market"]),
    }
