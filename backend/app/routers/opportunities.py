from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..audit import audit
from ..deps import Principal, need, principal, workspace_id_q
from ..models import Decision, Evidence, Experiment, Finding, Opportunity, OpportunityEvidence, OpportunityFinding, User, Workspace
from ..services import lineage, opportunity_ops, rescoring, scoring
from ..workers.queue import enqueue
from .serializers import evidence_json, experiments_json, findings_json, iso, opportunities_json, s

router = APIRouter(prefix="/opportunities", tags=["opportunities"])
STATUS_OF = {"accept": "accepted", "reject": "rejected", "defer": "deferred"}


class DecisionIn(BaseModel):
    decision: Literal["accept", "reject", "defer"]
    rationale: str = Field(min_length=3, max_length=4000)


class MergeIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=2, max_length=10)
    title: str | None = None
    rationale: str = Field(min_length=3, max_length=2000)


class Group(BaseModel):
    title: str
    evidence_ids: list[uuid.UUID]


class SplitIn(BaseModel):
    groups: list[Group] = Field(min_length=2, max_length=10)


class ScoreInputsIn(BaseModel):
    inputs: dict[str, float]
    note: str | None = Field(default=None, max_length=1000)


async def _get(p: Principal, oid: uuid.UUID) -> Opportunity:
    o = await p.session.get(Opportunity, oid)
    if o is None:
        raise HTTPException(404, "opportunity not found")
    return o


async def _one(p: Principal, o: Opportunity) -> dict:
    return (await opportunities_json(p.session, [o]))[0]


async def _user_name(p: Principal) -> str:
    return (await p.session.get(User, p.user_id)).name


@router.get("")
async def list_opps(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function"), status: str | None = None, sort: Literal["score", "created"] = "score") -> list[dict]:
    q = select(Opportunity).where(Opportunity.workspace_id == ws_id)
    q = q.where(Opportunity.status == status) if status else q.where(Opportunity.status != "merged")
    q = q.order_by(Opportunity.score.desc() if sort == "score" else Opportunity.created_at.desc())
    return await opportunities_json(p.session, list((await p.session.execute(q)).scalars()))


@router.get("/compare")
async def compare(ids: str = Query(...), p: Principal = Depends(principal, scope="function")) -> dict:
    try:
        uids = [uuid.UUID(x) for x in ids.split(",") if x.strip()]
    except ValueError as e:
        raise HTTPException(422, "ids must be a comma-separated list of UUIDs") from e
    if not 2 <= len(uids) <= 5:
        raise HTTPException(422, "compare 2 to 5 opportunities")
    rows = list((await p.session.execute(select(Opportunity).where(Opportunity.id.in_(uids)))).scalars())
    if len(rows) != len(set(uids)):
        raise HTTPException(404, "one or more opportunities not found")
    rows.sort(key=lambda o: -o.score)
    items = await opportunities_json(p.session, rows)
    expl = [scoring.explain_ranking(items[i], items[i + 1]) for i in range(len(items) - 1)]
    return {"items": items, "explanation": " | ".join(expl)}


@router.post("/merge")
async def merge(body: MergeIn, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    rows = list((await p.session.execute(select(Opportunity).where(Opportunity.id.in_(body.ids)).with_for_update())).scalars())
    if len(rows) != len(set(body.ids)):
        raise HTTPException(404, "one or more opportunities not found")
    try:
        keep = await opportunity_ops.merge(p.session, p.org_id, rows, body.title)
    except opportunity_ops.OpError as e:
        raise HTTPException(e.status_code, str(e)) from e
    ws = await p.session.get(Workspace, keep.workspace_id)
    rescoring.rescore(keep, ws.settings)
    await rescoring.refresh_ranking(p.session, keep.workspace_id)
    await audit(p.session, p.org_id, "opportunity.merged", actor_type="user", actor_id=p.user_id, target_type="opportunity", target_id=keep.id, workspace_id=keep.workspace_id,
                details={"merged_ids": [str(o.id) for o in rows if o.id != keep.id], "rationale": body.rationale})
    return await _one(p, keep)


@router.get("/{opportunity_id}")
async def detail(opportunity_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    db = p.session
    o = await _get(p, opportunity_id)
    base = await _one(p, o)
    evs = list((await db.execute(select(Evidence).join(OpportunityEvidence, OpportunityEvidence.evidence_id == Evidence.id).where(OpportunityEvidence.opportunity_id == o.id)
                                 .order_by(Evidence.source_timestamp.desc()).limit(100))).scalars())
    fnds = list((await db.execute(select(Finding).join(OpportunityFinding, OpportunityFinding.finding_id == Finding.id).where(OpportunityFinding.opportunity_id == o.id))).scalars())
    decs = (await db.execute(select(Decision, User.name).join(User, User.id == Decision.reviewer_id, isouter=True).where(Decision.opportunity_id == o.id).order_by(Decision.created_at.desc()))).all()
    exps = (await db.execute(select(Experiment.id, Experiment.title, Experiment.status).where(Experiment.opportunity_id == o.id).order_by(Experiment.created_at.desc()))).all()
    return {**base, "evidence": [evidence_json(e) for e in evs], "findings": await findings_json(db, fnds), "lineage": await lineage.opportunity_lineage(db, o),
            "decisions": [{"id": s(d.id), "decision": d.decision, "rationale": d.rationale, "reviewer_name": n, "created_at": iso(d.created_at)} for d, n in decs],
            "experiments": [{"id": s(i), "title": t, "status": st} for i, t, st in exps]}


@router.post("/{opportunity_id}/decision")
async def decide(opportunity_id: uuid.UUID, body: DecisionIn, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    o = (await p.session.execute(select(Opportunity).where(Opportunity.id == opportunity_id).with_for_update())).scalar_one_or_none()
    if o is None:
        raise HTTPException(404, "opportunity not found")
    if o.status in {"merged", "in_experiment"}:
        raise HTTPException(409, f"cannot record a decision on an opportunity that is {o.status}")
    if not body.rationale.strip():
        raise HTTPException(422, "rationale is required")
    n_ev, n_bad = (await p.session.execute(select(func.count(), func.count().filter(Evidence.verification_status != "verified")).select_from(Evidence)
                                           .join(OpportunityEvidence, OpportunityEvidence.evidence_id == Evidence.id).where(OpportunityEvidence.opportunity_id == o.id))).one()
    verified = n_ev > 0 and n_bad == 0  # snapshot used by WEBPD: every cited evidence item was still verified at decision time
    p.session.add(Decision(organization_id=p.org_id, workspace_id=o.workspace_id, opportunity_id=o.id, reviewer_id=p.user_id, decision=body.decision, rationale=body.rationale.strip(), evidence_verified=verified))
    prev = o.status
    o.status = STATUS_OF[body.decision]
    await audit(p.session, p.org_id, "opportunity.decision", actor_type="user", actor_id=p.user_id, target_type="opportunity", target_id=o.id, workspace_id=o.workspace_id,
                details={"decision": body.decision, "from": prev, "to": o.status, "evidence_verified": verified, "rationale": body.rationale.strip()})
    await p.session.flush()
    await rescoring.refresh_ranking(p.session, o.workspace_id)
    return await _one(p, o)


@router.post("/{opportunity_id}/split")
async def split(opportunity_id: uuid.UUID, body: SplitIn, p: Principal = Depends(need("pm"), scope="function")) -> list[dict]:
    o = await _get(p, opportunity_id)
    try:
        parts = await opportunity_ops.split(p.session, p.org_id, o, [g.model_dump() for g in body.groups])
    except opportunity_ops.OpError as e:
        raise HTTPException(e.status_code, str(e)) from e
    ws = await p.session.get(Workspace, o.workspace_id)
    for n in parts:
        rescoring.rescore(n, ws.settings)
    await p.session.flush()
    await rescoring.refresh_ranking(p.session, o.workspace_id)
    await audit(p.session, p.org_id, "opportunity.split", actor_type="user", actor_id=p.user_id, target_type="opportunity", target_id=o.id, workspace_id=o.workspace_id,
                details={"into": [str(n.id) for n in parts]})
    return await opportunities_json(p.session, parts)


@router.put("/{opportunity_id}/score-inputs")
async def score_inputs(opportunity_id: uuid.UUID, body: ScoreInputsIn, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    o = await _get(p, opportunity_id)
    if o.status == "merged":
        raise HTTPException(409, "merged opportunities cannot be rescored")
    before = {f: v.get("value") for f, v in (o.score_inputs or {}).items()}
    try:
        rescoring.apply_inputs(o, body.inputs, body.note, await _user_name(p))
        ws = await p.session.get(Workspace, o.workspace_id)
        rescoring.rescore(o, ws.settings)
    except scoring.ScoringError as e:
        raise HTTPException(422, str(e)) from e
    await p.session.flush()
    await rescoring.refresh_ranking(p.session, o.workspace_id)
    await audit(p.session, p.org_id, "opportunity.score_inputs_changed", actor_type="user", actor_id=p.user_id, target_type="opportunity", target_id=o.id, workspace_id=o.workspace_id,
                details={"before": before, "changes": {k: v for k, v in body.inputs.items() if k != "evidence_confidence"}, "note": body.note, "score": o.score})
    return await _one(p, o)


@router.post("/{opportunity_id}/experiments")
async def create_experiment(opportunity_id: uuid.UUID, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    o = await _get(p, opportunity_id)
    if o.status != "accepted":
        raise HTTPException(409, "experiments can only be drafted for accepted opportunities; record an 'accept' decision first")
    open_ = (await p.session.execute(select(Experiment.id).where(Experiment.opportunity_id == o.id, Experiment.status.in_(["drafting", "awaiting_review", "approved", "running"])).limit(1))).first()
    if open_:
        raise HTTPException(409, "this opportunity already has an experiment in progress")
    exp = Experiment(organization_id=p.org_id, workspace_id=o.workspace_id, opportunity_id=o.id, title=f"Experiment: {o.title}"[:300], status="drafting", created_by=p.user_id)
    p.session.add(exp)
    await p.session.flush()
    await enqueue(p.session, p.org_id, "draft_experiment", {"experiment_id": str(exp.id)}, dedupe_key=f"exp:{exp.id}")
    await audit(p.session, p.org_id, "experiment.requested", actor_type="user", actor_id=p.user_id, target_type="experiment", target_id=exp.id, workspace_id=o.workspace_id)
    return (await experiments_json(p.session, [exp]))[0]
