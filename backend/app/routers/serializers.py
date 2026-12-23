"""Row -> JSON shaping that matches docs/API.md. Batched helpers avoid N+1 queries on list endpoints."""
from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    AgentRun, Approval, Customer, Decision, Evidence, Experiment, ExperimentMetric, ExperimentResult, Finding, FindingEvidence,
    Integration, Investigation, Opportunity, OpportunityEvidence, OpportunityFinding, Signal, SyncJob, ToolExecution, User,
)


def iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def s(x) -> str | None:
    return str(x) if x is not None else None


# --------------------------------------------------------------------------- signals & evidence
def evidence_json(e: Evidence) -> dict:
    return {"id": s(e.id), "source_type": e.source_type, "source_record_id": e.source_record_id, "source_uri": e.source_uri,
            "source_timestamp": iso(e.source_timestamp), "excerpt": e.excerpt, "content_hash": e.content_hash,
            "retrieved_at": iso(e.retrieved_at), "verification_status": e.verification_status}


async def signals_json(session: AsyncSession, rows: Iterable[Signal]) -> list[dict]:
    rows = list(rows)
    cust_ids = {r.customer_id for r in rows if r.customer_id}
    custs = {c.id: c for c in (await session.execute(select(Customer).where(Customer.id.in_(cust_ids)))).scalars()} if cust_ids else {}
    ev = {}
    if rows:
        for e in (await session.execute(select(Evidence).where(Evidence.signal_id.in_([r.id for r in rows])).order_by(Evidence.retrieved_at.desc()))).scalars():
            ev.setdefault(e.signal_id, e.id)
    return [{
        "id": s(r.id), "source_type": r.source_type, "source_record_id": r.source_record_id, "source_uri": r.source_uri, "content": r.content,
        "source_timestamp": iso(r.source_timestamp), "product_area": r.product_area,
        "customer": ({"id": s(c.id), "name": c.name, "segment": c.segment} if (c := custs.get(r.customer_id)) else None),
        "sentiment": r.sentiment, "topics": list(r.topics or []), "quality_status": r.quality_status, "injection_flag": bool(r.injection_flag),
        "evidence_id": s(ev.get(r.id)),
    } for r in rows]


# --------------------------------------------------------------------------- investigations
def investigation_summary(inv: Investigation, opp_count: int = 0) -> dict:
    dur = int((inv.finished_at - inv.started_at).total_seconds() * 1000) if inv.finished_at and inv.started_at else None
    return {"id": s(inv.id), "question": inv.question, "status": inv.status, "created_at": iso(inv.created_at), "started_at": iso(inv.started_at),
            "finished_at": iso(inv.finished_at), "duration_ms": dur, "opportunity_count": opp_count}


async def opp_counts_for_investigations(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = (await session.execute(select(Opportunity.investigation_id, func.count()).where(Opportunity.investigation_id.in_(ids), Opportunity.status != "merged")
                                  .group_by(Opportunity.investigation_id))).all()
    return {r[0]: r[1] for r in rows}


def finding_json(f: Finding, evidence_ids: list[str]) -> dict:
    return {"id": s(f.id), "agent_name": f.agent_name, "kind": f.kind, "title": f.title, "summary": f.summary, "data": f.data, "confidence": f.confidence,
            "limitations": f.limitations or [], "evidence_ids": evidence_ids}


async def findings_json(session: AsyncSession, findings: list[Finding]) -> list[dict]:
    if not findings:
        return []
    links: dict[uuid.UUID, list[str]] = defaultdict(list)
    for fid, eid in (await session.execute(select(FindingEvidence.finding_id, FindingEvidence.evidence_id).where(FindingEvidence.finding_id.in_([f.id for f in findings])))).all():
        links[fid].append(str(eid))
    return [finding_json(f, links[f.id]) for f in findings]


def agent_run_json(a: AgentRun) -> dict:
    return {"id": s(a.id), "agent_name": a.agent_name, "status": a.status, "summary": a.summary, "duration_ms": a.duration_ms, "tool_calls": a.tool_calls,
            "confidence": a.confidence, "started_at": iso(a.started_at), "finished_at": iso(a.finished_at), "limitations": a.limitations or []}


def tool_json(t: ToolExecution) -> dict:
    return {"id": s(t.id), "agent_name": t.agent_name, "server": t.server, "tool_name": t.tool_name, "permission": t.permission, "status": t.status,
            "duration_ms": t.duration_ms, "error": t.error, "created_at": iso(t.created_at)}


# --------------------------------------------------------------------------- opportunities
async def opportunities_json(session: AsyncSession, rows: list[Opportunity]) -> list[dict]:
    if not rows:
        return []
    ids = [r.id for r in rows]
    ev_counts = dict((await session.execute(select(OpportunityEvidence.opportunity_id, func.count()).where(OpportunityEvidence.opportunity_id.in_(ids)).group_by(OpportunityEvidence.opportunity_id))).all())
    fmap: dict[uuid.UUID, list[str]] = defaultdict(list)
    for oid, fid in (await session.execute(select(OpportunityFinding.opportunity_id, OpportunityFinding.finding_id).where(OpportunityFinding.opportunity_id.in_(ids)))).all():
        fmap[oid].append(str(fid))
    latest: dict[uuid.UUID, tuple[Decision, str | None]] = {}
    drows = (await session.execute(select(Decision, User.name).join(User, User.id == Decision.reviewer_id, isouter=True).where(Decision.opportunity_id.in_(ids)).order_by(Decision.created_at.asc()))).all()
    for d, name in drows:
        latest[d.opportunity_id] = (d, name)
    out = []
    for o in rows:
        d = latest.get(o.id)
        out.append({
            "id": s(o.id), "title": o.title, "problem_statement": o.problem_statement, "status": o.status, "score": o.score, "scoring_method": o.scoring_method,
            "score_breakdown": o.score_breakdown, "evidence_confidence": o.evidence_confidence, "evidence_quality": o.evidence_quality,
            "observed_facts": o.observed_facts, "hypotheses": o.hypotheses, "contradictions": o.contradictions, "affected_segments": o.affected_segments, "scope": o.scope,
            "evidence_count": ev_counts.get(o.id, 0), "investigation_id": s(o.investigation_id), "finding_ids": fmap.get(o.id, []), "needs_review": o.needs_review,
            "rank_explanation": o.rank_explanation,
            "decision": ({"decision": d[0].decision, "rationale": d[0].rationale, "reviewer_name": d[1], "decided_at": iso(d[0].created_at)} if d else None),
            "created_at": iso(o.created_at),
        })
    return out


# --------------------------------------------------------------------------- approvals & experiments
async def approvals_json(session: AsyncSession, rows: list[Approval]) -> list[dict]:
    uids = {r.decided_by for r in rows if r.decided_by}
    names = {u.id: u.name for u in (await session.execute(select(User).where(User.id.in_(uids)))).scalars()} if uids else {}
    return [{
        "id": s(a.id), "action_type": a.action_type, "permission": a.permission, "required_role": a.required_role, "status": a.status, "payload": a.action_payload,
        "payload_hash": a.payload_hash, "requested_by": a.requested_by, "decided_by_name": names.get(a.decided_by), "decided_at": iso(a.decided_at),
        "decision_note": a.decision_note, "executed_at": iso(a.executed_at), "execution_result": a.execution_result, "experiment_id": s(a.experiment_id),
        "expires_at": iso(a.expires_at), "created_at": iso(a.created_at),
    } for a in rows]


def metric_json(m: ExperimentMetric) -> dict:
    return {"id": s(m.id), "metric_name": m.metric_name, "kind": m.kind, "direction": m.direction, "baseline": m.baseline, "target": m.target, "unit": m.unit, "description": m.description}


async def experiments_json(session: AsyncSession, rows: list[Experiment]) -> list[dict]:
    if not rows:
        return []
    ids = [r.id for r in rows]
    metrics: dict[uuid.UUID, list[ExperimentMetric]] = defaultdict(list)
    for m in (await session.execute(select(ExperimentMetric).where(ExperimentMetric.experiment_id.in_(ids)).order_by(ExperimentMetric.metric_name))).scalars():
        metrics[m.experiment_id].append(m)
    results: dict[uuid.UUID, list[ExperimentResult]] = defaultdict(list)
    for r in (await session.execute(select(ExperimentResult).where(ExperimentResult.experiment_id.in_(ids)).order_by(ExperimentResult.collected_at.desc()))).scalars():
        results[r.experiment_id].append(r)
    aps: dict[uuid.UUID, Approval] = {}
    for a in (await session.execute(select(Approval).where(Approval.experiment_id.in_(ids)).order_by(Approval.created_at.asc()))).scalars():
        aps[a.experiment_id] = a
    ap_json = {x["id"]: x for x in await approvals_json(session, list(aps.values()))}
    out = []
    for e in rows:
        ms = metrics.get(e.id, [])
        primary = next((m for m in ms if m.kind == "primary"), None)
        a = aps.get(e.id)
        out.append({
            "id": s(e.id), "opportunity_id": s(e.opportunity_id), "title": e.title, "status": e.status, "problem_hypothesis": e.problem_hypothesis, "proposed_solution": e.proposed_solution,
            "hypothesis": e.hypothesis, "control": e.control, "variant": e.variant, "target_population": e.target_population, "measurement_window_days": e.measurement_window_days,
            "primary_metric": metric_json(primary) if primary else None, "guardrail_metrics": [metric_json(m) for m in ms if m.kind == "guardrail"],
            "sample_size": e.sample_size, "risks": e.risks or [], "measurement_plan": e.measurement_plan or {}, "success_criteria": e.success_criteria or {},
            "validation": e.validation or {"passed": False, "issues": []}, "approval": ap_json.get(s(a.id)) if a else None, "external_ref": e.external_ref,
            "results": [{"id": s(r.id), "collected_at": iso(r.collected_at), "data": r.data, "verdict": r.verdict, "evaluation": r.evaluation} for r in results.get(e.id, [])],
            "created_at": iso(e.created_at), "error": e.error,
        })
    return out


# --------------------------------------------------------------------------- integrations
def integration_json(i: Integration) -> dict:
    return {"id": s(i.id), "provider": i.provider, "kind": i.kind, "status": i.status, "last_synced_at": iso(i.last_synced_at), "config": i.config or {}}


def sync_job_json(j: SyncJob) -> dict:
    return {"id": s(j.id), "integration_id": s(j.integration_id), "status": j.status, "cursor": j.cursor, "stats": j.stats or {}, "error": j.error,
            "started_at": iso(j.started_at), "finished_at": iso(j.finished_at)}


def clean(obj: Any) -> Any:
    return obj
