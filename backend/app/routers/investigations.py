from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..audit import audit
from ..config import settings
from ..deps import Principal, ensure_workspace, need, principal, workspace_id_q
from ..models import AgentRun, Finding, Investigation, Opportunity, ToolExecution
from ..utils import utcnow
from ..workers.queue import enqueue
from .serializers import agent_run_json, findings_json, investigation_summary, opp_counts_for_investigations, opportunities_json, tool_json

router = APIRouter(prefix="/investigations", tags=["investigations"])


class InvestigationIn(BaseModel):
    workspace_id: uuid.UUID
    question: str = Field(min_length=5, max_length=2000)


@router.post("")
async def create(body: InvestigationIn, p: Principal = Depends(need("analyst"), scope="function")) -> dict:
    ws_id = await ensure_workspace(p, body.workspace_id)
    inv = Investigation(organization_id=p.org_id, workspace_id=ws_id, created_by=p.user_id, question=body.question.strip(), status="queued")
    p.session.add(inv)
    await p.session.flush()
    await enqueue(p.session, p.org_id, "run_investigation", {"investigation_id": str(inv.id)}, dedupe_key=f"inv:{inv.id}")
    await audit(p.session, p.org_id, "investigation.created", actor_type="user", actor_id=p.user_id, target_type="investigation", target_id=inv.id, workspace_id=ws_id)
    return investigation_summary(inv, 0)


@router.get("")
async def list_investigations(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function"), limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    rows = list((await p.session.execute(select(Investigation).where(Investigation.workspace_id == ws_id).order_by(Investigation.created_at.desc()).limit(limit))).scalars())
    counts = await opp_counts_for_investigations(p.session, [r.id for r in rows])
    return [investigation_summary(r, counts.get(r.id, 0)) for r in rows]


async def _load(p: Principal, inv_id: uuid.UUID) -> Investigation:
    inv = await p.session.get(Investigation, inv_id)
    if inv is None:
        raise HTTPException(404, "investigation not found")
    return inv


@router.get("/{investigation_id}")
async def detail(investigation_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    db = p.session
    inv = await _load(p, investigation_id)
    runs = list((await db.execute(select(AgentRun).where(AgentRun.investigation_id == inv.id).order_by(AgentRun.started_at))).scalars())
    tools = list((await db.execute(select(ToolExecution).where(ToolExecution.investigation_id == inv.id).order_by(ToolExecution.created_at).limit(300))).scalars())
    findings = list((await db.execute(select(Finding).where(Finding.investigation_id == inv.id).order_by(Finding.created_at))).scalars())
    opps = list((await db.execute(select(Opportunity).where(Opportunity.investigation_id == inv.id, Opportunity.status != "merged").order_by(Opportunity.score.desc()))).scalars())
    plan = inv.plan
    plan_out = {"tasks": [{"task_id": t["task_id"], "agent": t["agent"], "objective": t["objective"], "depends_on": t.get("depends_on", [])} for t in plan["tasks"]], "mode": plan.get("mode", "standard")} if plan else None
    specialists = [r for r in runs if r.agent_name not in {"orchestrator", "policy_gate"}]
    return {
        **investigation_summary(inv, len(opps)),
        "plan": plan_out,
        "agent_runs": [agent_run_json(r) for r in runs],
        "tool_executions": [tool_json(t) for t in tools],
        "findings": await findings_json(db, findings),
        "opportunities": await opportunities_json(db, opps),
        "claim_assessment": (inv.result or {}).get("claim_assessment"),
        "limitations": inv.limitations or [],
        "gate": inv.gate,
        "stats": {"tool_calls": len(tools), "agents_completed": sum(1 for r in specialists if r.status in {"completed", "partial"}),
                  "agents_total": len(plan["tasks"]) if plan else 0, "opportunities": len(opps), "tokens_used": inv.tokens_used, "cost_usd": round(inv.cost_usd or 0.0, 4)},
        "error": inv.error,
    }


@router.post("/{investigation_id}/resume")
async def resume(investigation_id: uuid.UUID, p: Principal = Depends(need("analyst"), scope="function")) -> dict:
    inv = await _load(p, investigation_id)
    stale_running = inv.status == "running" and inv.started_at and utcnow() - inv.started_at > timedelta(seconds=2 * settings.investigation_deadline_seconds)
    if inv.status != "failed" and not stale_running:
        raise HTTPException(409, f"investigation is '{inv.status}'; only failed or interrupted runs can be resumed")
    inv.status, inv.error = "queued", None
    await enqueue(p.session, p.org_id, "run_investigation", {"investigation_id": str(inv.id)}, dedupe_key=f"inv:{inv.id}:resume:{uuid.uuid4().hex[:8]}")
    await audit(p.session, p.org_id, "investigation.resumed", actor_type="user", actor_id=p.user_id, target_type="investigation", target_id=inv.id, workspace_id=inv.workspace_id)
    counts = await opp_counts_for_investigations(p.session, [inv.id])
    return investigation_summary(inv, counts.get(inv.id, 0))
