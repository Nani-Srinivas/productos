"""Ingestion pipeline (separate from agent execution):

raw landing -> schema validation/normalisation -> dedup + identity resolution -> PII redaction
-> injection flagging -> topics/sentiment -> embedding -> signal + evidence rows.
Failures go to a dead-letter table instead of failing the whole batch."""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import (
    AnalyticsEvent, Customer, DeadLetter, Document, DocumentChunk, EngItem, Evidence, MarketSource, RawRecord, Signal,
)
from ..utils import parse_dt, payload_hash, sha256_hex, utcnow
from .embeddings import embed_texts
from .nlp import fingerprint, sentiment_for, topics_for
from .redaction import redact
from .untrusted import is_suspicious

log = logging.getLogger(__name__)
MAX_CONTENT = 8000


@dataclass
class IngestStats:
    fetched: int = 0
    ingested: int = 0
    duplicates: int = 0
    updated: int = 0
    dead_lettered: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"fetched": self.fetched, "ingested": self.ingested, "duplicates": self.duplicates,
                "updated": self.updated, "dead_lettered": self.dead_lettered}


# --------------------------------------------------------------------------- source contracts
class SignalIn(BaseModel):
    source_record_id: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)
    timestamp: datetime
    source_uri: str | None = None
    customer_id: str | None = None
    customer_name: str | None = None
    segment: str | None = None
    plan: str | None = None
    arr: float | None = None
    product_area: str | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def _ts(cls, v: Any) -> datetime:
        return parse_dt(v)

    @field_validator("content")
    @classmethod
    def _content(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("empty content")
        return v[:MAX_CONTENT]


class EventIn(BaseModel):
    event: str = Field(min_length=1, max_length=120)
    user_key: str = Field(min_length=1, max_length=200)
    ts: datetime
    external_id: str | None = None
    segment: str | None = None
    plan: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)

    @field_validator("ts", mode="before")
    @classmethod
    def _ts(cls, v: Any) -> datetime:
        return parse_dt(v)


class EngIn(BaseModel):
    kind: str = "issue"
    external_id: str
    title: str
    body: str = ""
    status: str = "open"
    labels: list[str] = Field(default_factory=list)
    url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    provider: str = "internal"

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def _ts(cls, v: Any) -> datetime | None:
        return parse_dt(v) if v else None


class MarketIn(BaseModel):
    competitor: str
    url: str
    title: str
    content: str
    published_at: datetime | None = None
    approved: bool = True
    features: list[str] = Field(default_factory=list)

    @field_validator("published_at", mode="before")
    @classmethod
    def _ts(cls, v: Any) -> datetime | None:
        return parse_dt(v) if v else None


# --------------------------------------------------------------------------- helpers
async def _dead_letter(session, org_id, ws_id, integration_id, source_type, record, err: str, stats: IngestStats) -> None:
    rid = None
    if isinstance(record, dict):
        rid = str(record.get("source_record_id") or record.get("id") or record.get("external_id") or "")[:200] or None
    session.add(DeadLetter(organization_id=org_id, workspace_id=ws_id, integration_id=integration_id,
                           source_type=source_type, source_record_id=rid,
                           payload=record if isinstance(record, dict) else {"raw": str(record)[:2000]}, error=err[:1000]))
    stats.dead_lettered += 1


async def _resolve_customer(session: AsyncSession, org_id, ws_id, rec: SignalIn) -> Customer | None:
    if not rec.customer_id:
        return None
    stmt = (
        pg_insert(Customer)
        .values(id=uuid.uuid4(), organization_id=org_id, workspace_id=ws_id, external_id=rec.customer_id,
                name=rec.customer_name or rec.customer_id, segment=rec.segment, plan=rec.plan, arr=rec.arr or 0.0)
        .on_conflict_do_update(
            index_elements=["workspace_id", "external_id"],
            set_={
                "name": func.coalesce(rec.customer_name, Customer.name),
                "segment": func.coalesce(rec.segment, Customer.segment),
                "plan": func.coalesce(rec.plan, Customer.plan),
                "arr": func.greatest(Customer.arr, rec.arr or 0.0),
            },
        )
        .returning(Customer.id)
    )
    cid = (await session.execute(stmt)).scalar_one()
    return await session.get(Customer, cid)


async def ingest_customers(session: AsyncSession, org_id, ws_id, records: list[dict]) -> int:
    """CRM-style customer master data (id, name, segment, plan, arr). Gives analyses a true denominator."""
    n = 0
    for r in records:
        if not r.get("id"):
            continue
        await session.execute(
            pg_insert(Customer).values(id=uuid.uuid4(), organization_id=org_id, workspace_id=ws_id, external_id=str(r["id"]),
                name=r.get("name") or str(r["id"]), segment=r.get("segment"), plan=r.get("plan"), arr=float(r.get("arr") or 0))
            .on_conflict_do_update(index_elements=["workspace_id", "external_id"],
                set_={"name": r.get("name") or str(r["id"]), "segment": r.get("segment"), "plan": r.get("plan"), "arr": float(r.get("arr") or 0)}))
        n += 1
    return n


async def ingest_signals(
    session: AsyncSession, org_id: uuid.UUID, ws_id: uuid.UUID, source_type: str, records: list[dict],
    integration_id: uuid.UUID | None = None,
) -> IngestStats:
    stats = IngestStats(fetched=len(records))
    pending: list[tuple[Signal, str]] = []

    for raw in records:
        try:
            rec = SignalIn.model_validate(raw)
        except ValidationError as e:
            await _dead_letter(session, org_id, ws_id, integration_id, source_type, raw, f"schema: {e.errors()[0]['msg']}", stats)
            continue
        try:
            phash = payload_hash(raw)
            res = await session.execute(
                pg_insert(RawRecord).values(organization_id=org_id, workspace_id=ws_id, integration_id=integration_id,
                    source_type=source_type, source_record_id=rec.source_record_id, payload=raw, payload_hash=phash)
                .on_conflict_do_nothing().returning(RawRecord.id))
            if res.scalar_one_or_none() is None:  # identical payload already landed
                stats.duplicates += 1
                continue

            content, pii = redact(rec.content)
            chash = "sha256:" + sha256_hex(content)
            injection = is_suspicious(content)
            customer = await _resolve_customer(session, org_id, ws_id, rec)
            segment = rec.segment or (customer.segment if customer else None)
            fp = fingerprint(content)

            existing = (await session.execute(select(Signal).where(
                Signal.workspace_id == ws_id, Signal.source_type == source_type,
                Signal.source_record_id == rec.source_record_id))).scalar_one_or_none()

            if existing:
                if existing.content_hash == chash:
                    stats.duplicates += 1
                    continue
                # source record changed: new version, old evidence becomes stale, new evidence row is created
                await session.execute(update(Evidence).where(Evidence.signal_id == existing.id).values(verification_status="stale"))
                existing.content, existing.content_hash, existing.fingerprint = content, chash, fp
                existing.version += 1
                existing.sentiment, existing.topics = sentiment_for(content), topics_for(content)
                existing.injection_flag, existing.pii_types = injection, pii
                existing.quality_status = "flagged" if injection else "ok"
                existing.source_timestamp = rec.timestamp
                session.add(Evidence(organization_id=org_id, workspace_id=ws_id, signal_id=existing.id, source_type=source_type,
                    source_record_id=rec.source_record_id, source_uri=rec.source_uri, source_timestamp=rec.timestamp,
                    excerpt=content[:500], content_hash=chash, verification_status="verified"))
                pending.append((existing, content))
                stats.updated += 1
                continue

            # near-duplicate: same customer saying the same thing (any source) or identical normalised text
            dup_of: uuid.UUID | None = None
            q = select(Signal.id).where(Signal.workspace_id == ws_id, Signal.fingerprint == fp,
                                        Signal.quality_status != "duplicate", Signal.deleted_at.is_(None))
            if rec.customer_id:
                q = q.where(Signal.customer_external_id == rec.customer_id)
            dup_of = (await session.execute(q.limit(1))).scalar_one_or_none()

            status = "duplicate" if dup_of else "flagged" if injection else "suspicious" if len(content) < 8 else "ok"
            sig = Signal(
                organization_id=org_id, workspace_id=ws_id, integration_id=integration_id, source_type=source_type,
                source_record_id=rec.source_record_id, source_uri=rec.source_uri,
                customer_id=customer.id if customer else None, customer_external_id=rec.customer_id,
                content=content, content_hash=chash, fingerprint=fp, source_timestamp=rec.timestamp,
                product_area=rec.product_area, segment=segment, sentiment=sentiment_for(content),
                topics=topics_for(content), quality_status=status, duplicate_of=dup_of,
                injection_flag=injection, pii_types=pii)
            session.add(sig)
            await session.flush()
            session.add(Evidence(organization_id=org_id, workspace_id=ws_id, signal_id=sig.id, source_type=source_type,
                source_record_id=rec.source_record_id, source_uri=rec.source_uri, source_timestamp=rec.timestamp,
                excerpt=content[:500], content_hash=chash, verification_status="verified"))
            pending.append((sig, content))
            if dup_of:
                stats.duplicates += 1
            else:
                stats.ingested += 1
        except Exception as e:  # one bad record must not sink the batch
            log.exception("ingest failure")
            await _dead_letter(session, org_id, ws_id, integration_id, source_type, raw, f"{type(e).__name__}: {e}", stats)

    if pending:
        vecs = await embed_texts([c for _, c in pending])
        for (sig, _), vec in zip(pending, vecs):
            sig.embedding = vec
    await session.flush()
    return stats


async def ingest_events(session: AsyncSession, org_id, ws_id, records: list[dict], integration_id=None) -> IngestStats:
    stats = IngestStats(fetched=len(records))
    rows: list[dict] = []
    for raw in records:
        try:
            e = EventIn.model_validate(raw)
            rows.append(dict(organization_id=org_id, workspace_id=ws_id, external_id=e.external_id, user_key=e.user_key,
                             event=e.event, ts=e.ts, segment=e.segment, plan=e.plan, properties=e.properties))
        except ValidationError as err:
            await _dead_letter(session, org_id, ws_id, integration_id, "analytics_event", raw, f"schema: {err.errors()[0]['msg']}", stats)
    for i in range(0, len(rows), 2000):
        chunk = rows[i : i + 2000]
        res = await session.execute(pg_insert(AnalyticsEvent).values(chunk).on_conflict_do_nothing().returning(AnalyticsEvent.id))
        n = len(res.fetchall())
        stats.ingested += n
        stats.duplicates += len(chunk) - n
    return stats


async def ingest_eng_items(session: AsyncSession, org_id, ws_id, records: list[dict], integration_id=None) -> IngestStats:
    stats = IngestStats(fetched=len(records))
    for raw in records:
        try:
            r = EngIn.model_validate(raw)
        except ValidationError as err:
            await _dead_letter(session, org_id, ws_id, integration_id, "eng_item", raw, f"schema: {err.errors()[0]['msg']}", stats)
            continue
        body, _ = redact(r.body)
        stmt = (pg_insert(EngItem).values(organization_id=org_id, workspace_id=ws_id, provider=r.provider, kind=r.kind,
                external_id=r.external_id, title=r.title, body=body, status=r.status, labels=r.labels, url=r.url,
                created_at_src=r.created_at, updated_at_src=r.updated_at, meta=r.meta)
            .on_conflict_do_update(index_elements=["workspace_id", "provider", "kind", "external_id"],
                set_={"title": r.title, "body": body, "status": r.status, "labels": r.labels, "updated_at_src": r.updated_at})
            .returning(EngItem.id))
        await session.execute(stmt)
        stats.ingested += 1
    return stats


async def ingest_market(session: AsyncSession, org_id, ws_id, records: list[dict]) -> IngestStats:
    stats = IngestStats(fetched=len(records))
    for raw in records:
        try:
            m = MarketIn.model_validate(raw)
        except ValidationError as err:
            await _dead_letter(session, org_id, ws_id, None, "market", raw, f"schema: {err.errors()[0]['msg']}", stats)
            continue
        session.add(MarketSource(organization_id=org_id, workspace_id=ws_id, **m.model_dump()))
        stats.ingested += 1
    return stats


# --------------------------------------------------------------------------- documents (RAG)
def chunk_text(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    text = text.strip()
    if not text:
        return []
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
        else:
            if cur:
                chunks.append(cur)
            while len(p) > size:
                chunks.append(p[:size])
                p = p[size - overlap :]
            cur = p
    if cur:
        chunks.append(cur)
    return chunks


async def ingest_document(session: AsyncSession, org_id, ws_id, title: str, text: str) -> tuple[uuid.UUID, int]:
    clean, _ = redact(text)
    chash = "sha256:" + sha256_hex(clean)
    prev = (await session.execute(select(Document).where(Document.workspace_id == ws_id, Document.title == title)
                                  .order_by(Document.version.desc()).limit(1))).scalar_one_or_none()
    if prev and prev.content_hash == chash:
        n = (await session.execute(select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == prev.id))).scalar_one()
        return prev.id, n
    doc = Document(organization_id=org_id, workspace_id=ws_id, title=title, version=(prev.version + 1) if prev else 1, content_hash=chash)
    session.add(doc)
    await session.flush()
    chunks = chunk_text(clean)
    vecs = await embed_texts(chunks) if chunks else []
    for i, (c, v) in enumerate(zip(chunks, vecs)):
        session.add(DocumentChunk(organization_id=org_id, workspace_id=ws_id, document_id=doc.id, chunk_index=i, chunk_text=c, embedding=v))
    return doc.id, len(chunks)


# --------------------------------------------------------------------------- retention / deletion
async def purge_expired(session: AsyncSession, org_id, ws_id, retention_days: int | None = None) -> dict[str, int]:
    days = retention_days or settings.data_retention_days
    cutoff = utcnow() - timedelta(days=days)
    out: dict[str, int] = {}
    old_ids = (await session.execute(select(Signal.id).where(Signal.workspace_id == ws_id, Signal.source_timestamp < cutoff))).scalars().all()
    if old_ids:
        await session.execute(update(Evidence).where(Evidence.signal_id.in_(old_ids)).values(verification_status="source_deleted"))
        await session.execute(delete(Signal).where(Signal.id.in_(old_ids)))
    out["signals"] = len(old_ids)
    r = await session.execute(delete(RawRecord).where(RawRecord.workspace_id == ws_id, RawRecord.received_at < cutoff))
    out["raw_records"] = r.rowcount or 0
    r = await session.execute(delete(AnalyticsEvent).where(AnalyticsEvent.workspace_id == ws_id, AnalyticsEvent.ts < cutoff))
    out["analytics_events"] = r.rowcount or 0
    return out


async def refresh_staleness(session: AsyncSession, ws_id: uuid.UUID) -> int:
    """Mark evidence older than `stale_after_days` as stale so recommendations can surface freshness."""
    cutoff = utcnow() - timedelta(days=settings.stale_after_days * 3)
    r = await session.execute(update(Evidence).where(Evidence.workspace_id == ws_id, Evidence.verification_status == "verified",
                                                     Evidence.source_timestamp < cutoff).values(verification_status="stale"))
    return r.rowcount or 0
