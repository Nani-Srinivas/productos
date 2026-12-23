"""North-star (WEBPD) and supporting product metrics, computed from the system of record (never estimated).

WEBPD = Weekly Evidence-Backed Product Decisions: decisions (accept / reject / defer) a human recorded in the week on an
opportunity whose cited evidence was all still verified at decision time (`Decision.evidence_verified`)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Decision, Experiment, Investigation, Opportunity, Workspace
from ..utils import utcnow


def week_start(dt):
    d = dt.date()
    return d - timedelta(days=d.weekday())


async def webpd_series(session: AsyncSession, ws_id: uuid.UUID, weeks: int = 12) -> list[dict]:
    this_monday = week_start(utcnow())
    first = this_monday - timedelta(weeks=weeks - 1)
    rows = (await session.execute(text("""
        select (date_trunc('week', created_at at time zone 'UTC'))::date as wk, count(*) from decisions
        where workspace_id = :w and evidence_verified and created_at >= :since group by 1"""), {"w": ws_id, "since": first})).all()
    by = {r[0]: r[1] for r in rows}
    return [{"week_start": (first + timedelta(weeks=i)).isoformat(), "count": int(by.get(first + timedelta(weeks=i), 0))} for i in range(weeks)]


async def north_star(session: AsyncSession, ws_id: uuid.UUID) -> dict:
    series = await webpd_series(session, ws_id)
    ws = await session.get(Workspace, ws_id)
    first_inv = (await session.execute(select(func.min(Investigation.created_at)).where(Investigation.workspace_id == ws_id))).scalar_one()
    inv_total = (await session.execute(select(func.count()).select_from(Investigation).where(Investigation.workspace_id == ws_id))).scalar_one()
    inv_done = (await session.execute(select(Investigation.status, func.count()).where(Investigation.workspace_id == ws_id, Investigation.status.in_(["completed", "partial", "failed"]))
                                      .group_by(Investigation.status))).all()
    done = dict(inv_done)
    finished = sum(done.values())
    avg_cost = (await session.execute(select(func.avg(Investigation.cost_usd)).where(Investigation.workspace_id == ws_id, Investigation.status.in_(["completed", "partial"])))).scalar_one()
    dec = (await session.execute(select(Decision.decision, Decision.evidence_verified, func.count()).where(Decision.workspace_id == ws_id).group_by(Decision.decision, Decision.evidence_verified))).all()
    n_dec = sum(r[2] for r in dec)
    n_ver = sum(r[2] for r in dec if r[1])
    n_acc = sum(r[2] for r in dec if r[0] == "accept")
    accepted_opps = (await session.execute(select(func.count()).select_from(Opportunity).where(Opportunity.workspace_id == ws_id, Opportunity.status.in_(["accepted", "in_experiment"])))).scalar_one()
    with_exp = (await session.execute(select(func.count(func.distinct(Experiment.opportunity_id))).where(Experiment.workspace_id == ws_id, Experiment.status.in_(["approved", "running", "completed"])))).scalar_one()
    return {
        "webpd": series, "current_week": series[-1]["count"],
        "supporting": {
            "time_to_first_investigation_s": round((first_inv - ws.created_at).total_seconds(), 1) if first_inv else None,
            "investigations_per_workspace": inv_total,
            "evidence_backed_decision_rate": round(n_ver / n_dec, 3) if n_dec else None,
            "recommendation_acceptance_rate": round(n_acc / n_dec, 3) if n_dec else None,
            "experiment_conversion_rate": round(with_exp / accepted_opps, 3) if accepted_opps else None,
            "cost_per_investigation_usd": round(float(avg_cost), 4) if avg_cost is not None else None,
            "workflow_failure_rate": round(done.get("failed", 0) / finished, 3) if finished else None,
        },
    }
