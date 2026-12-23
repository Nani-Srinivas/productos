"""Tenant-scoped hybrid retrieval over signals: Postgres full-text + (pgvector | python cosine) fused with RRF.
Duplicates and soft-deleted rows are excluded by default so counts reflect independent evidence."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import Customer, DocumentChunk, Evidence, Signal
from .embeddings import cosine, embed_one
from .nlp import query_terms


def _filters(ws_id, source_types, product_area, segment, topic, include_duplicates, since=None):
    conds = [Signal.workspace_id == ws_id, Signal.deleted_at.is_(None)]
    if source_types:
        conds.append(Signal.source_type.in_(source_types))
    if product_area:
        conds.append(Signal.product_area == product_area)
    if segment:
        conds.append(Signal.segment == segment)
    if topic:
        conds.append(Signal.topics.any(topic))
    if not include_duplicates:
        conds.append(Signal.quality_status != "duplicate")
    if since is not None:
        conds.append(Signal.source_timestamp >= since)
    return conds


async def search_signals(
    session: AsyncSession, ws_id: uuid.UUID, query: str | None, *, source_types: list[str] | None = None,
    product_area: str | None = None, segment: str | None = None, topic: str | None = None, limit: int = 25,
    include_duplicates: bool = False, since=None,
) -> list[Signal]:
    conds = _filters(ws_id, source_types, product_area, segment, topic, include_duplicates, since)
    if not query or not query.strip():
        q = select(Signal).where(and_(*conds)).order_by(Signal.source_timestamp.desc()).limit(limit)
        return list((await session.execute(q)).scalars())

    terms = query_terms(query)
    ranked: dict[uuid.UUID, float] = {}
    rows: dict[uuid.UUID, Signal] = {}

    if terms:
        tsq = func.to_tsquery("english", " | ".join(t.replace("'", "") for t in terms))
        rank = func.ts_rank_cd(func.to_tsvector("english", Signal.content), tsq)
        kw = (await session.execute(select(Signal, rank).where(and_(*conds), func.to_tsvector("english", Signal.content).op("@@")(tsq))
                                    .order_by(rank.desc()).limit(limit * 3))).all()
        for i, (s, _) in enumerate(kw):
            rows[s.id] = s
            ranked[s.id] = ranked.get(s.id, 0) + 1 / (60 + i)

    qvec = await embed_one(query)
    if settings.use_pgvector:
        dist = Signal.embedding.cosine_distance(qvec)
        sem = (await session.execute(select(Signal).where(and_(*conds), Signal.embedding.is_not(None)).order_by(dist).limit(limit * 3))).scalars().all()
    else:  # no pgvector: re-rank a bounded recent candidate set in Python
        cand = (await session.execute(select(Signal).where(and_(*conds), Signal.embedding.is_not(None)).order_by(Signal.source_timestamp.desc()).limit(3000))).scalars().all()
        sem = sorted(cand, key=lambda s: -cosine(qvec, list(s.embedding)))[: limit * 3]
    for i, s in enumerate(sem):
        rows[s.id] = s
        ranked[s.id] = ranked.get(s.id, 0) + 1 / (60 + i)

    top = sorted(ranked, key=lambda k: -ranked[k])[:limit]
    return [rows[k] for k in top]


async def search_documents(session: AsyncSession, ws_id: uuid.UUID, query: str, limit: int = 5) -> list[DocumentChunk]:
    qvec = await embed_one(query)
    if settings.use_pgvector:
        q = select(DocumentChunk).where(DocumentChunk.workspace_id == ws_id).order_by(DocumentChunk.embedding.cosine_distance(qvec)).limit(limit)
        return list((await session.execute(q)).scalars())
    cand = (await session.execute(select(DocumentChunk).where(DocumentChunk.workspace_id == ws_id).limit(2000))).scalars().all()
    return sorted(cand, key=lambda c: -cosine(qvec, list(c.embedding or [])))[:limit]


async def topic_stats(session: AsyncSession, ws_id: uuid.UUID, *, source_types: list[str] | None = None, days: int | None = None) -> list[dict[str, Any]]:
    """Full-population aggregates (not a sample). Independent evidence = non-duplicate, non-quarantined records;
    `unique_customers` counts identified customers only, `unknown_identity` counts records with no customer id."""
    sql = """
      with base as (
        select s.*, t.topic as topic_ from signals s, unnest(s.topics) as t(topic)
        where s.workspace_id=:w and s.deleted_at is null
          and (cast(:types as text[]) is null or s.source_type = any(:types))
          and (cast(:days as int) is null or s.source_timestamp >= now() - make_interval(days => :days))),
      good as (select * from base where quality_status not in ('duplicate','flagged')),
      aff as (select * from good where sentiment <> 'positive'),
      tot as (select coalesce(sum(arr),0) arr from customers where workspace_id=:w),
      ncust as (select count(*) n from customers where workspace_id=:w),
      agg as (
        select topic_ as topic, count(*) records,
               count(distinct customer_external_id) unique_customers,
               count(*) filter (where customer_external_id is null) unknown_identity,
               count(*) filter (where sentiment='negative')::float / nullif(count(*),0) negative_share,
               count(*) filter (where source_timestamp >= now() - interval '30 days') last_30d,
               count(*) filter (where source_timestamp < now() - interval '30 days' and source_timestamp >= now() - interval '60 days') prev_30d,
               count(*) filter (where source_type='feedback') feedback_records,
               count(*) filter (where source_type='support_ticket') ticket_records,
               count(distinct customer_external_id) filter (where sentiment <> 'positive') affected_unique
        from good group by topic_),
      dups as (select topic_ as topic, count(*) filter (where quality_status='duplicate') duplicates, count(*) filter (where quality_status='flagged') quarantined from base group by topic_),
      arr as (select g.topic_ as topic, coalesce(sum(c.arr),0) arr from (select distinct topic_, customer_id from aff where customer_id is not null) g join customers c on c.id=g.customer_id group by g.topic_),
      seg as (select topic_ as topic, jsonb_object_agg(coalesce(segment,'unknown'), n) segs from (select topic_, segment, count(distinct customer_external_id) n from aff where customer_external_id is not null group by topic_, segment) x group by topic_)
      select a.*, coalesce(d.duplicates,0) duplicates, coalesce(d.quarantined,0) quarantined, coalesce(r.arr,0) affected_arr, (select arr from tot) total_arr,
             (select n from ncust) total_customers, coalesce(sg.segs,'{}'::jsonb) segs
      from agg a left join dups d using (topic) left join arr r using (topic) left join seg sg using (topic) order by a.records desc"""
    rows = (await session.execute(text(sql), {"w": ws_id, "types": source_types, "days": days})).mappings().all()
    out = []
    for r in rows:
        out.append({"topic": r["topic"], "count": r["records"], "unique_customers": r["unique_customers"], "unknown_identity": r["unknown_identity"],
                    "negative_share": round(r["negative_share"] or 0, 3), "last_30d": r["last_30d"], "prev_30d": r["prev_30d"],
                    "affected_unique_customers": r["affected_unique"], "feedback_records": r["feedback_records"], "ticket_records": r["ticket_records"],
                    "duplicates_removed": r["duplicates"], "quarantined": r["quarantined"],
                    "total_customers": r["total_customers"], "customer_share": round(r["unique_customers"] / r["total_customers"], 4) if r["total_customers"] else None,
                    "affected_arr_share": round(float(r["affected_arr"]) / float(r["total_arr"]), 4) if r["total_arr"] else None,
                    "segments": dict(r["segs"])})
    return out


async def segment_summary(session: AsyncSession, ws_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (await session.execute(select(Customer.segment, func.count(), func.coalesce(func.sum(Customer.arr), 0.0)).where(Customer.workspace_id == ws_id).group_by(Customer.segment))).all()
    total_c = sum(r[1] for r in rows) or 1
    total_arr = sum(r[2] for r in rows) or 1.0
    return [{"segment": r[0] or "unknown", "customers": r[1], "customer_share": round(r[1] / total_c, 4), "arr": round(r[2], 2), "arr_share": round(r[2] / total_arr, 4)} for r in rows]


async def evidence_for_signals(session: AsyncSession, signal_ids: list[uuid.UUID]) -> dict[uuid.UUID, Evidence]:
    if not signal_ids:
        return {}
    rows = (await session.execute(select(Evidence).where(Evidence.signal_id.in_(signal_ids), Evidence.verification_status == "verified")
                                  .order_by(Evidence.retrieved_at.desc()))).scalars().all()
    out: dict[uuid.UUID, Evidence] = {}
    for e in rows:
        out.setdefault(e.signal_id, e)
    return out
