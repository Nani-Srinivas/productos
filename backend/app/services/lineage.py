"""Evidence lineage: Signal -> Evidence -> Finding -> Opportunity -> Decision -> Experiment, and reverse dependency lookup
(used to answer "what is affected if this evidence is deleted or wrong?")."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Decision, Evidence, Experiment, Finding, FindingEvidence, Opportunity, OpportunityEvidence, OpportunityFinding, Signal

MAX_EVIDENCE_NODES = 25


def _t(x: str, n: int = 90) -> str:
    return x if len(x) <= n else x[: n - 1] + "…"


async def dependents(session: AsyncSession, evidence_ids: list[uuid.UUID]) -> dict[str, list[dict]]:
    if not evidence_ids:
        return {"findings": [], "opportunities": [], "decisions": [], "experiments": []}
    fnd = (await session.execute(select(Finding.id, Finding.title).join(FindingEvidence, FindingEvidence.finding_id == Finding.id).where(FindingEvidence.evidence_id.in_(evidence_ids)).distinct())).all()
    opp_rows = (await session.execute(select(Opportunity.id, Opportunity.title).join(OpportunityEvidence, OpportunityEvidence.opportunity_id == Opportunity.id)
                                      .where(OpportunityEvidence.evidence_id.in_(evidence_ids)).distinct())).all()
    opp_ids = [r[0] for r in opp_rows]
    decs, exps = [], []
    if opp_ids:
        decs = (await session.execute(select(Decision.id, Decision.decision, Opportunity.title).join(Opportunity, Opportunity.id == Decision.opportunity_id).where(Decision.opportunity_id.in_(opp_ids)))).all()
        exps = (await session.execute(select(Experiment.id, Experiment.title).where(Experiment.opportunity_id.in_(opp_ids)))).all()
    return {"findings": [{"id": str(i), "title": t} for i, t in fnd], "opportunities": [{"id": str(i), "title": t} for i, t in opp_rows],
            "decisions": [{"id": str(i), "title": f"{d}: {t}"} for i, d, t in decs], "experiments": [{"id": str(i), "title": t} for i, t in exps]}


async def opportunity_lineage(session: AsyncSession, opp: Opportunity) -> dict:
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def node(id_: uuid.UUID | str, type_: str, label: str) -> str:
        k = str(id_)
        nodes.setdefault(k, {"id": k, "type": type_, "label": _t(label)})
        return k

    o = node(opp.id, "opportunity", opp.title)
    evs = (await session.execute(select(Evidence).join(OpportunityEvidence, OpportunityEvidence.evidence_id == Evidence.id).where(OpportunityEvidence.opportunity_id == opp.id)
                                 .order_by(Evidence.source_timestamp.desc()).limit(MAX_EVIDENCE_NODES))).scalars().all()
    sig_ids = [e.signal_id for e in evs if e.signal_id]
    sigs = {x.id: x for x in (await session.execute(select(Signal).where(Signal.id.in_(sig_ids)))).scalars()} if sig_ids else {}
    for e in evs:
        en = node(e.id, "evidence", f"{e.source_type} {e.source_record_id}: {e.excerpt}")
        if e.signal_id and e.signal_id in sigs:
            sn = node(e.signal_id, "signal", f"{sigs[e.signal_id].source_type} {sigs[e.signal_id].source_record_id}")
            edges.append({"from": sn, "to": en})
        edges.append({"from": en, "to": o})
    fnds = (await session.execute(select(Finding).join(OpportunityFinding, OpportunityFinding.finding_id == Finding.id).where(OpportunityFinding.opportunity_id == opp.id))).scalars().all()
    shown = {str(e.id) for e in evs}
    for f in fnds:
        fn = node(f.id, "finding", f"{f.agent_name}: {f.title}")
        edges.append({"from": fn, "to": o})
        for (eid,) in (await session.execute(select(FindingEvidence.evidence_id).where(FindingEvidence.finding_id == f.id))).all():
            if str(eid) in shown:
                edges.append({"from": str(eid), "to": fn})
    for d in (await session.execute(select(Decision).where(Decision.opportunity_id == opp.id).order_by(Decision.created_at))).scalars():
        edges.append({"from": o, "to": node(d.id, "decision", f"{d.decision}: {d.rationale}")})
    for x in (await session.execute(select(Experiment).where(Experiment.opportunity_id == opp.id).order_by(Experiment.created_at))).scalars():
        edges.append({"from": o, "to": node(x.id, "experiment", x.title)})
    return {"nodes": list(nodes.values()), "edges": edges}
