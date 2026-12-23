"""Human curation of opportunities: merge, split and evidence-derived scope. All numbers are recomputed from the
underlying evidence by trusted code (never carried over from model text)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Customer, Evidence, Opportunity, OpportunityEvidence, OpportunityFinding, Signal
from ..utils import utcnow
from . import scoring


class OpError(Exception):
    def __init__(self, msg: str, status_code: int = 409):
        super().__init__(msg)
        self.status_code = status_code


async def scope_from_evidence(session: AsyncSession, ws_id: uuid.UUID, evidence_ids: list[uuid.UUID]) -> dict:
    rows = (await session.execute(select(Evidence.source_type, Evidence.source_timestamp, Signal.customer_external_id, Signal.customer_id, Signal.segment)
                                  .join(Signal, Signal.id == Evidence.signal_id, isouter=True).where(Evidence.id.in_(evidence_ids)))).all() if evidence_ids else []
    total = len(rows)
    cust_ext = {r[2] for r in rows if r[2]}
    cust_ids = {r[3] for r in rows if r[3]}
    unknown = sum(1 for r in rows if not r[2])
    recent_cut = utcnow() - timedelta(days=90)
    recent = sum(1 for r in rows if r[1] and r[1] >= recent_cut)
    arr = 0.0
    segs: dict[str, int] = {}
    if cust_ids:
        for seg, n, a in (await session.execute(select(Customer.segment, func.count(), func.coalesce(func.sum(Customer.arr), 0.0)).where(Customer.id.in_(cust_ids)).group_by(Customer.segment))).all():
            segs[seg or "unknown"] = n
            arr += float(a)
    total_arr = float((await session.execute(select(func.coalesce(func.sum(Customer.arr), 0.0)).where(Customer.workspace_id == ws_id))).scalar_one())
    n_cust = (await session.execute(select(func.count()).select_from(Customer).where(Customer.workspace_id == ws_id))).scalar_one()
    return {"total_records": total, "unique_customers": len(cust_ext), "unknown": unknown, "source_types": len({r[0] for r in rows}), "recent_share": recent / total if total else 0.0,
            "arr_share": round(arr / total_arr, 4) if total_arr else None, "segments": segs, "customer_share": round(len(cust_ext) / n_cust, 4) if n_cust else None}


def _refresh_confidence(opp: Opportunity, sc: dict, has_quant: bool) -> None:
    conf, _ = scoring.evidence_confidence(scoring.EvidenceStats(
        total_records=sc["total_records"], unique_customers=sc["unique_customers"], source_types=max(1, sc["source_types"] + (1 if has_quant else 0)), has_quantitative=has_quant,
        recent_share=sc["recent_share"], contradiction_count=len(opp.contradictions or []), unknown_customer_share=(sc["unknown"] / sc["total_records"]) if sc["total_records"] else 0.0))
    opp.evidence_confidence, opp.evidence_quality = conf, scoring.quality_label(conf)
    inputs = dict(opp.score_inputs or {})
    inputs["evidence_confidence"] = {"value": conf * 100, "source": "computed", "explanation": "recomputed from the combined evidence after a human merge/split"}
    opp.score_inputs = inputs


def _apply_scope(opp: Opportunity, sc: dict, prev_scopes: list[dict]) -> None:
    seg_total = max(1, sc["unique_customers"])
    opp.affected_segments = [{"segment": k, "customers": n, "share": round(n / seg_total, 3)} for k, n in sorted(sc["segments"].items(), key=lambda x: -x[1])]
    drops = [x.get("funnel_drop_pct") for x in prev_scopes if x.get("funnel_drop_pct") is not None]
    opp.scope = {"unique_customers": sc["unique_customers"], "total_records": sc["total_records"], "duplicate_records_removed": sum(x.get("duplicate_records_removed", 0) for x in prev_scopes),
                 "arr_share": sc["arr_share"], "funnel_drop_pct": max(drops) if drops else None, "unknown_identity_records": sc["unknown"], "customer_share": sc["customer_share"]}


def _union(lists: list[list[dict]]) -> list[dict]:
    seen, out = set(), []
    for lst in lists:
        for x in lst or []:
            k = x.get("statement")
            if k not in seen:
                seen.add(k)
                out.append(x)
    return out


async def _ev_ids(session: AsyncSession, opp_id: uuid.UUID) -> list[uuid.UUID]:
    return list((await session.execute(select(OpportunityEvidence.evidence_id).where(OpportunityEvidence.opportunity_id == opp_id))).scalars())


async def merge(session: AsyncSession, org_id: uuid.UUID, opps: list[Opportunity], title: str | None) -> Opportunity:
    if len(opps) < 2:
        raise OpError("merge needs at least two opportunities", 422)
    if len({o.workspace_id for o in opps}) != 1:
        raise OpError("opportunities must belong to the same workspace", 422)
    bad = [o for o in opps if o.status in {"merged", "in_experiment"}]
    if bad:
        raise OpError(f"cannot merge opportunities that are {bad[0].status}")
    opps = sorted(opps, key=lambda o: -o.score)
    keep, rest = opps[0], opps[1:]
    ev_ids = set(await _ev_ids(session, keep.id))
    for o in rest:
        ev_ids |= set(await _ev_ids(session, o.id))
        fids = (await session.execute(select(OpportunityFinding.finding_id).where(OpportunityFinding.opportunity_id == o.id))).scalars().all()
        for f in fids:
            await session.execute(pg_insert(OpportunityFinding).values(opportunity_id=keep.id, finding_id=f, organization_id=org_id).on_conflict_do_nothing())
    for e in ev_ids:
        await session.execute(pg_insert(OpportunityEvidence).values(opportunity_id=keep.id, evidence_id=e, organization_id=org_id).on_conflict_do_nothing())
    keep.observed_facts = _union([o.observed_facts for o in opps])
    keep.hypotheses = _union([o.hypotheses for o in opps])
    keep.contradictions = _union([o.contradictions for o in opps])
    if title and title.strip():
        keep.title = title.strip()
    sc = await scope_from_evidence(session, keep.workspace_id, list(ev_ids))
    prev = [o.scope or {} for o in opps]
    _apply_scope(keep, sc, prev)
    _refresh_confidence(keep, sc, has_quant=any((o.scope or {}).get("funnel_drop_pct") is not None for o in opps))
    keep.needs_review = True  # a merged opportunity should be re-read by a human
    for o in rest:
        o.status, o.merged_into = "merged", keep.id
    return keep


async def split(session: AsyncSession, org_id: uuid.UUID, opp: Opportunity, groups: list[dict]) -> list[Opportunity]:
    if opp.status in {"merged", "in_experiment"}:
        raise OpError(f"cannot split an opportunity that is {opp.status}")
    if len(groups) < 2:
        raise OpError("split needs at least two groups", 422)
    original = set(await _ev_ids(session, opp.id))
    seen: set[uuid.UUID] = set()
    parsed = []
    for g in groups:
        ids = {uuid.UUID(str(x)) for x in g.get("evidence_ids", [])}
        if not ids or not (g.get("title") or "").strip():
            raise OpError("every group needs a title and at least one evidence id", 422)
        if ids - original:
            raise OpError("a group references evidence that is not part of this opportunity", 422)
        if ids & seen:
            raise OpError("an evidence item cannot be in two groups", 422)
        seen |= ids
        parsed.append((g["title"].strip(), ids))
    if seen != original:
        raise OpError("every piece of evidence must be assigned to exactly one group", 422)
    fids = (await session.execute(select(OpportunityFinding.finding_id).where(OpportunityFinding.opportunity_id == opp.id))).scalars().all()
    out: list[Opportunity] = []
    for title, ids in parsed:
        n = Opportunity(organization_id=org_id, workspace_id=opp.workspace_id, investigation_id=opp.investigation_id, title=title, problem_statement=opp.problem_statement, topic=opp.topic,
                        observed_facts=opp.observed_facts, hypotheses=opp.hypotheses, contradictions=opp.contradictions, score_inputs=dict(opp.score_inputs or {}), scoring_method=opp.scoring_method,
                        status="candidate", fingerprint=f"split:{uuid.uuid4().hex[:12]}", needs_review=True)
        session.add(n)
        await session.flush()
        for e in ids:
            session.add(OpportunityEvidence(opportunity_id=n.id, evidence_id=e, organization_id=org_id))
        for f in fids:
            session.add(OpportunityFinding(opportunity_id=n.id, finding_id=f, organization_id=org_id))
        sc = await scope_from_evidence(session, opp.workspace_id, list(ids))
        _apply_scope(n, sc, [{"duplicate_records_removed": 0, "funnel_drop_pct": (opp.scope or {}).get("funnel_drop_pct")}])
        _refresh_confidence(n, sc, has_quant=(opp.scope or {}).get("funnel_drop_pct") is not None)
        out.append(n)
    opp.status, opp.merged_into = "merged", out[0].id  # superseded by its parts; hidden from lists, kept for lineage/audit
    return out
