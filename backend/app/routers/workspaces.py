from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..audit import audit
from ..config import settings as cfg
from ..deps import Principal, ensure_workspace, need, principal
from ..models import AnalyticsEvent, Approval, EngItem, Experiment, Investigation, MarketSource, Opportunity, Signal, Workspace
from ..seed.loader import load_demo_data
from ..services import metrics, rescoring
from ..services.scoring import ScoringError
from ..services.workspace_settings import merged, validate
from ..utils import utcnow
from .serializers import investigation_summary, iso, opp_counts_for_investigations, s

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def ws_json(w: Workspace) -> dict:
    return {"id": s(w.id), "name": w.name, "created_at": iso(w.created_at)}


@router.get("")
async def list_workspaces(p: Principal = Depends(principal, scope="function")) -> list[dict]:
    return [ws_json(w) for w in (await p.session.execute(select(Workspace).order_by(Workspace.created_at))).scalars()]


@router.post("")
async def create_workspace(body: WorkspaceIn, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    w = Workspace(organization_id=p.org_id, name=body.name.strip(), settings=merged({}))
    p.session.add(w)
    await p.session.flush()
    await audit(p.session, p.org_id, "workspace.created", actor_type="user", actor_id=p.user_id, target_type="workspace", target_id=w.id, workspace_id=w.id)
    return ws_json(w)


@router.get("/{workspace_id}/overview")
async def overview(workspace_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    ws_id = await ensure_workspace(p, workspace_id)
    db = p.session
    count = lambda col, *c: db.execute(select(func.count()).select_from(col).where(col.workspace_id == ws_id, *c))  # noqa: E731
    signals = (await count(Signal, Signal.deleted_at.is_(None))).scalar_one()
    opps = (await count(Opportunity, Opportunity.status.notin_(["merged", "rejected"]))).scalar_one()
    pending_dec = (await count(Opportunity, Opportunity.status == "candidate")).scalar_one()
    active_exp = (await count(Experiment, Experiment.status.in_(["awaiting_review", "approved", "running"]))).scalar_one()
    pending_ap = (await count(Approval, Approval.status == "pending")).scalar_one()
    stale_cut = utcnow().timestamp() - cfg.stale_after_days * 86400

    def row(source: str, n: int, last) -> dict:
        return {"source_type": source, "count": n, "last_signal_at": iso(last), "stale": bool(last is None or last.timestamp() < stale_cut) if n else False}

    fresh = []
    for src, n, last in (await db.execute(select(Signal.source_type, func.count(), func.max(Signal.source_timestamp)).where(Signal.workspace_id == ws_id, Signal.deleted_at.is_(None)).group_by(Signal.source_type))).all():
        fresh.append(row(src, n, last))
    n, last = (await db.execute(select(func.count(), func.max(AnalyticsEvent.ts)).where(AnalyticsEvent.workspace_id == ws_id))).one()
    fresh.append(row("analytics_events", n, last))
    n, last = (await db.execute(select(func.count(), func.max(EngItem.updated_at_src)).where(EngItem.workspace_id == ws_id))).one()
    fresh.append(row("engineering", n, last))
    n, last = (await db.execute(select(func.count(), func.max(MarketSource.retrieved_at)).where(MarketSource.workspace_id == ws_id))).one()
    fresh.append(row("market", n, last))
    invs = list((await db.execute(select(Investigation).where(Investigation.workspace_id == ws_id).order_by(Investigation.created_at.desc()).limit(5))).scalars())
    counts = await opp_counts_for_investigations(db, [i.id for i in invs])
    series = await metrics.webpd_series(db, ws_id)
    return {"signals_collected": signals, "opportunities": opps, "pending_decisions": pending_dec, "active_experiments": active_exp, "pending_approvals": pending_ap,
            "webpd_this_week": series[-1]["count"], "data_freshness": fresh, "recent_investigations": [investigation_summary(i, counts.get(i.id, 0)) for i in invs]}


@router.post("/{workspace_id}/demo-data")
async def demo_data(workspace_id: uuid.UUID, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    ws_id = await ensure_workspace(p, workspace_id)
    counts = await load_demo_data(p.session, p.org_id, ws_id)
    await audit(p.session, p.org_id, "workspace.demo_data_loaded", actor_type="user", actor_id=p.user_id, target_type="workspace", target_id=ws_id, workspace_id=ws_id, details=counts)
    return {"status": "done", "counts": counts}


@router.get("/{workspace_id}/settings")
async def get_settings(workspace_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    ws_id = await ensure_workspace(p, workspace_id)
    return merged((await p.session.get(Workspace, ws_id)).settings)


@router.put("/{workspace_id}/settings")
async def put_settings(workspace_id: uuid.UUID, body: dict, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    ws_id = await ensure_workspace(p, workspace_id)
    try:
        new = validate(body)
    except (ValueError, ScoringError) as e:
        raise HTTPException(422, str(e)) from e
    w = await p.session.get(Workspace, ws_id)
    w.settings = new
    n_rescored = await rescoring.rescore_workspace(p.session, ws_id, new)
    await audit(p.session, p.org_id, "workspace.settings_updated", actor_type="user", actor_id=p.user_id, target_type="workspace", target_id=ws_id, workspace_id=ws_id,
                details={"scoring": new["scoring"], "retention_days": new["retention_days"], "opportunities_rescored": n_rescored})
    return new
