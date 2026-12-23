from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..audit import audit
from ..deps import Principal, need, principal, workspace_id_q
from ..evals import gates as gates_mod
from ..models import Evaluation, EvalRun, Investigation, Opportunity
from ..services import metrics
from ..workers.queue import enqueue
from .serializers import iso, s

evaluation = APIRouter(prefix="/evaluation", tags=["evaluation"])
metrics_router = APIRouter(prefix="/metrics", tags=["metrics"])


class RunIn(BaseModel):
    scenarios: Annotated[int, Field(ge=1, le=100)] = 100


def run_json(r: EvalRun, detail: bool = False) -> dict:
    out = {"id": s(r.id), "status": r.status, "started_at": iso(r.started_at), "finished_at": iso(r.finished_at), "summary": r.summary}
    if detail:
        out["scenario_results"] = r.scenario_results or []
    return out


@evaluation.get("/summary")
async def summary(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function")) -> dict:
    db = p.session
    latest = (await db.execute(select(EvalRun).where(EvalRun.status == "completed").order_by(EvalRun.started_at.desc()).limit(1))).scalar_one_or_none()
    gates = (latest.summary or {}).get("gates") if latest else None
    if not gates:
        gates = gates_mod.evaluate({})
    n_inv = (await db.execute(select(func.count()).select_from(Investigation).where(Investigation.workspace_id == ws_id, Investigation.status.in_(["completed", "partial"])))).scalar_one()
    rows = (await db.execute(select(Evaluation.metric, func.avg(Evaluation.score)).join(Investigation, Investigation.id == Evaluation.investigation_id)
                             .where(Investigation.workspace_id == ws_id, Evaluation.metric.in_(["citation_validity", "claim_support"])).group_by(Evaluation.metric))).all()
    m = {k: (round(float(v) * 100, 2) if v is not None else None) for k, v in rows}
    avg_conf = (await db.execute(select(func.avg(Opportunity.evidence_confidence)).where(Opportunity.workspace_id == ws_id, Opportunity.status != "merged"))).scalar_one()
    return {"gates": gates, "live": {"investigations": n_inv, "citation_validity": m.get("citation_validity"), "claim_support": m.get("claim_support"),
                                     "avg_confidence": round(float(avg_conf), 3) if avg_conf is not None else None},
            "latest_run": run_json(latest) if latest else None}


@evaluation.post("/run")
async def start_run(body: RunIn | None = None, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    n = (body.scenarios if body else 100)
    active = (await p.session.execute(select(EvalRun.id).where(EvalRun.status.in_(["queued", "running"])).limit(1))).first()
    if active:
        raise HTTPException(409, "an evaluation run is already queued or running")
    run = EvalRun(organization_id=p.org_id, status="queued")
    p.session.add(run)
    await p.session.flush()
    await enqueue(p.session, p.org_id, "eval_run", {"run_id": str(run.id), "scenarios": n}, dedupe_key=f"eval:{run.id}")
    await audit(p.session, p.org_id, "evaluation.run_requested", actor_type="user", actor_id=p.user_id, target_type="eval_run", target_id=run.id, details={"scenarios": n})
    return {"run_id": s(run.id), "status": "queued"}


@evaluation.get("/runs")
async def runs(p: Principal = Depends(principal, scope="function")) -> list[dict]:
    rows = (await p.session.execute(select(EvalRun).order_by(EvalRun.started_at.desc()).limit(20))).scalars()
    return [run_json(r) for r in rows]


@evaluation.get("/runs/{run_id}")
async def get_run(run_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    r = await p.session.get(EvalRun, run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    return run_json(r, detail=True)


@metrics_router.get("/north-star")
async def north_star(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function")) -> dict:
    return await metrics.north_star(p.session, ws_id)
