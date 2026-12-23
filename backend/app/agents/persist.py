"""Persist verified investigation output: findings, opportunities (upsert by topic fingerprint so re-running an
investigation refreshes rather than duplicates), evidence links and gate evaluations."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import audit
from ..models import (Evaluation, Finding, FindingEvidence, Opportunity, OpportunityEvidence, OpportunityFinding)


async def persist_results(s: AsyncSession, org_id: uuid.UUID, ws_id: uuid.UUID, inv_id: uuid.UUID, envelopes: dict[str, dict], synth: dict, gate: dict) -> list[uuid.UUID]:
    await s.execute(delete(Finding).where(Finding.investigation_id == inv_id))  # idempotent on resume
    topic_findings: dict[tuple[str, str | None], uuid.UUID] = {}
    shared_findings: list[uuid.UUID] = []
    for env in list(envelopes.values()) + [synth]:
        for f in env["findings"]:
            if f["kind"] == "opportunity_candidate":
                continue
            row = Finding(organization_id=org_id, workspace_id=ws_id, investigation_id=inv_id, agent_name=env["agent"], kind=f["kind"], title=f["title"][:500], summary=f.get("summary", ""),
                          data=f.get("data", {}), confidence=f["confidence"], limitations=f.get("limitations", []))
            s.add(row)
            await s.flush()
            for e in dict.fromkeys(f.get("evidence_ids", [])):
                s.add(FindingEvidence(finding_id=row.id, evidence_id=uuid.UUID(e), organization_id=org_id))
            topic = f.get("data", {}).get("topic")
            topic_findings[(f["kind"], topic)] = row.id
            if topic is None:
                shared_findings.append(row.id)

    opp_ids: list[uuid.UUID] = []
    for f in synth["findings"]:
        if f["kind"] != "opportunity_candidate":
            continue
        c = f["data"]
        existing = (await s.execute(select(Opportunity).where(Opportunity.workspace_id == ws_id, Opportunity.fingerprint == c["fingerprint"],
                                                                Opportunity.status.notin_(["merged", "rejected"])).order_by(Opportunity.created_at.desc()))).scalars().first()
        vals: dict[str, Any] = dict(
            investigation_id=inv_id, title=c["title"], problem_statement=c["problem_statement"], topic=c["topic"], observed_facts=c["observed_facts"], hypotheses=c["hypotheses"],
            contradictions=c["contradictions"], affected_segments=c["affected_segments"], scope=c["scope"], score_inputs=c["score_inputs"], scoring_method=c["scoring_method"],
            score=c["score"], score_breakdown=c["score_breakdown"], evidence_confidence=c["evidence_confidence"], evidence_quality=c["evidence_quality"],
            rank_explanation=c["rank_explanation"], needs_review=c["needs_review"] or not gate["passed"])
        if existing:
            for k, v in vals.items():
                setattr(existing, k, v)
            opp = existing
            await s.execute(delete(OpportunityEvidence).where(OpportunityEvidence.opportunity_id == opp.id))
            await s.execute(delete(OpportunityFinding).where(OpportunityFinding.opportunity_id == opp.id))
            await audit(s, org_id, "opportunity.refreshed", actor_type="agent", actor_id="agent:opportunity_experiment", target_type="opportunity", target_id=opp.id, workspace_id=ws_id,
                        details={"investigation_id": str(inv_id), "score": c["score"]})
        else:
            opp = Opportunity(organization_id=org_id, workspace_id=ws_id, fingerprint=c["fingerprint"], status="candidate", **vals)
            s.add(opp)
            await s.flush()
            await audit(s, org_id, "opportunity.created", actor_type="agent", actor_id="agent:opportunity_experiment", target_type="opportunity", target_id=opp.id, workspace_id=ws_id,
                        details={"investigation_id": str(inv_id), "score": c["score"]})
        for e in dict.fromkeys(c["evidence_ids"]):
            s.add(OpportunityEvidence(opportunity_id=opp.id, evidence_id=uuid.UUID(e), organization_id=org_id))
        linked = {topic_findings.get(("pain_point_cluster", c["topic"])), topic_findings.get(("existing_work", c["topic"]))} | set(shared_findings)
        for fid in filter(None, linked):
            s.add(OpportunityFinding(opportunity_id=opp.id, finding_id=fid, organization_id=org_id))
        opp_ids.append(opp.id)

    for name, val in gate["metrics"].items():
        s.add(Evaluation(organization_id=org_id, investigation_id=inv_id, evaluator="evidence_policy_gate", metric=name, score=float(val), details={}))
    return opp_ids
