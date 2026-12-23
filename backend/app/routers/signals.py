from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import and_, func, select

from ..audit import audit
from ..deps import Principal, ensure_workspace, need, principal, workspace_id_q
from ..models import Evidence, Integration, Signal
from ..services import connectors, ingestion, lineage, retrieval
from .serializers import evidence_json, s, signals_json

router = APIRouter(prefix="/signals", tags=["signals"])
MAX_UPLOAD = 5 * 1024 * 1024
MAX_ROWS = 20_000
SOURCE_KIND = {"feedback": "feedback", "support_ticket": "support_tickets"}


async def _read(file: UploadFile, limit: int) -> bytes:
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"file too large (max {limit // (1024 * 1024)} MB)")
    return data


@router.get("")
async def list_signals(
    ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function"), q: str | None = None, source_type: str | None = None,
    product_area: str | None = None, segment: str | None = None, topic: str | None = None, quality_status: str | None = None,
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
) -> dict:
    db = p.session
    if q and q.strip():
        found = await retrieval.search_signals(db, ws_id, q, source_types=[source_type] if source_type else None, product_area=product_area, segment=segment, topic=topic,
                                               limit=min(offset + limit, 200), include_duplicates=True)
        if quality_status:
            found = [x for x in found if x.quality_status == quality_status]
        return {"items": await signals_json(db, found[offset: offset + limit]), "total": len(found)}
    conds = retrieval._filters(ws_id, [source_type] if source_type else None, product_area, segment, topic, True)
    if quality_status:
        conds.append(Signal.quality_status == quality_status)
    total = (await db.execute(select(func.count()).select_from(Signal).where(and_(*conds)))).scalar_one()
    rows = (await db.execute(select(Signal).where(and_(*conds)).order_by(Signal.source_timestamp.desc()).limit(limit).offset(offset))).scalars().all()
    return {"items": await signals_json(db, rows), "total": total}


@router.get("/topics")
async def topics(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function")) -> list[dict]:
    st = await retrieval.topic_stats(p.session, ws_id)
    return [{"topic": t["topic"], "count": t["count"], "unique_customers": t["unique_customers"], "negative_share": t["negative_share"]} for t in st]


@router.post("/import-csv")
async def import_csv(workspace_id: uuid.UUID = Form(...), source_type: str = Form(...), file: UploadFile = File(...), p: Principal = Depends(need("analyst"), scope="function")) -> dict:
    ws_id = await ensure_workspace(p, workspace_id)
    if source_type not in SOURCE_KIND:
        raise HTTPException(422, "source_type must be 'feedback' or 'support_ticket'")
    try:
        records = connectors.parse_csv(await _read(file, MAX_UPLOAD))
    except (UnicodeDecodeError, ValueError) as e:
        raise HTTPException(422, f"could not parse CSV: {e}") from e
    if len(records) > MAX_ROWS:
        raise HTTPException(413, f"too many rows (max {MAX_ROWS})")
    kind = SOURCE_KIND[source_type]
    integ = (await p.session.execute(select(Integration).where(Integration.workspace_id == ws_id, Integration.provider == "csv", Integration.kind == kind))).scalars().first()
    if integ is None:
        integ = Integration(organization_id=p.org_id, workspace_id=ws_id, provider="csv", kind=kind, config={})
        p.session.add(integ)
        await p.session.flush()
    if any(r.get("customer_id") for r in records):  # keep the customer dimension (segment/ARR) in sync when the CSV carries it
        await ingestion.ingest_customers(p.session, p.org_id, ws_id, [{"id": r["customer_id"], "name": r.get("customer_name"), "segment": r.get("segment"), "plan": r.get("plan"), "arr": r.get("arr")}
                                                                      for r in records if r.get("customer_id")])
    st = await ingestion.ingest_signals(p.session, p.org_id, ws_id, source_type, records, integ.id)
    await audit(p.session, p.org_id, "signals.csv_imported", actor_type="user", actor_id=p.user_id, target_type="integration", target_id=integ.id, workspace_id=ws_id, details=st.as_dict())
    return {"imported": st.ingested + st.updated, "duplicates": st.duplicates, "dead_lettered": st.dead_lettered}


@router.post("/documents")
async def upload_document(workspace_id: uuid.UUID = Form(...), title: str = Form(..., min_length=1, max_length=300), file: UploadFile = File(...), p: Principal = Depends(need("analyst"), scope="function")) -> dict:
    ws_id = await ensure_workspace(p, workspace_id)
    if not (file.filename or "").lower().endswith((".md", ".txt", ".markdown")):
        raise HTTPException(422, "only .md and .txt documents are supported")
    try:
        text = (await _read(file, 1024 * 1024)).decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise HTTPException(422, "document must be UTF-8 text") from e
    doc_id, chunks = await ingestion.ingest_document(p.session, p.org_id, ws_id, title.strip(), text)
    await audit(p.session, p.org_id, "document.uploaded", actor_type="user", actor_id=p.user_id, target_type="document", target_id=doc_id, workspace_id=ws_id, details={"chunks": chunks})
    return {"document_id": s(doc_id), "chunks": chunks}


@router.get("/{signal_id}")
async def get_signal(signal_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    db = p.session
    sig = await db.get(Signal, signal_id)
    if sig is None:
        raise HTTPException(404, "signal not found")
    item = (await signals_json(db, [sig]))[0]
    evs = list((await db.execute(select(Evidence).where(Evidence.signal_id == sig.id).order_by(Evidence.retrieved_at.desc()))).scalars())
    dep = await lineage.dependents(db, [e.id for e in evs])
    return {**item, "evidence": [evidence_json(e) for e in evs], "dependents": {"findings": dep["findings"], "opportunities": dep["opportunities"]}, "duplicate_of": s(sig.duplicate_of)}
