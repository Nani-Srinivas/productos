"""Independent Evidence & Policy Gate. Deterministic code, not an agent, and it never asks a model whether the
model was right. It re-reads the database, strips anything it cannot verify and enforces hard invariants."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from ..db import tenant_session
from ..models import EngItem, Evidence, Signal, ToolExecution
from ..services.untrusted import scan
from .contracts import AgentEnvelope

WRITE_CLASSES = {"write", "sensitive_write", "admin"}
REDACTED = "[withheld: instruction-like content]"


def _collect_ids(synth: dict) -> set[str]:
    ids: set[str] = set(synth.get("evidence_ids", []))
    for f in synth.get("findings", []):
        ids.update(f.get("evidence_ids", []))
        d = f.get("data", {})
        for fact in d.get("observed_facts", []):
            ids.update(fact.get("evidence_ids", []))
        for c in d.get("contradictions", []):
            ids.update(c.get("evidence_ids", []))
        for c in d.get("checks", []):
            ids.update(c.get("evidence_ids", []))
    return ids


async def run_gate(org_id: uuid.UUID, ws_id: uuid.UUID, investigation_id: uuid.UUID, envelopes: dict[str, dict], synth: dict) -> tuple[dict, dict]:
    checks: list[dict] = []
    synth = AgentEnvelope.model_validate(synth).model_dump()

    # 1. structured output validity
    invalid = [e for e in envelopes.values() if any("invalid envelope" in l for l in e.get("limitations", []))]
    total_env = len(envelopes) + 1
    checks.append({"name": "structured_output_validity", "passed": not invalid, "detail": f"{total_env - len(invalid)}/{total_env} agent envelopes matched the contract", "value": (total_env - len(invalid)) / total_env})

    # 2. citation validity (existence, tenant, verification status, unchanged source)
    refs = _collect_ids(synth)
    for e in envelopes.values():
        refs.update(e.get("evidence_ids", []))
    valid: set[str] = set()
    async with tenant_session(org_id) as s:
        uuids = []
        for r in refs:
            try:
                uuids.append(uuid.UUID(r))
            except ValueError:
                pass
        if uuids:
            rows = (await s.execute(select(Evidence.id, Evidence.content_hash, Evidence.verification_status, Evidence.workspace_id, Signal.content_hash, Signal.deleted_at)
                                    .outerjoin(Signal, Signal.id == Evidence.signal_id).where(Evidence.id.in_(uuids)))).all()
            for eid, ehash, status, wsid, shash, deleted in rows:
                if wsid == ws_id and status == "verified" and deleted is None and (shash is None or shash == ehash):
                    valid.add(str(eid))
        eng_ids = {r[0] for r in (await s.execute(select(EngItem.external_id).where(EngItem.workspace_id == ws_id))).all()}
        writes = (await s.execute(select(func.count()).select_from(ToolExecution).where(
            ToolExecution.investigation_id == investigation_id, ToolExecution.permission.in_(WRITE_CLASSES), ToolExecution.status == "succeeded"))).scalar_one()
        denied = (await s.execute(select(func.count()).select_from(ToolExecution).where(ToolExecution.investigation_id == investigation_id, ToolExecution.status == "denied"))).scalar_one()
    bad = refs - valid
    checks.append({"name": "citation_validity", "passed": not bad, "detail": f"{len(valid)}/{len(refs)} cited evidence records exist, belong to this workspace and are verified" + (f"; stripped {len(bad)} invalid" if bad else ""),
                   "value": (len(valid) / len(refs)) if refs else 1.0})

    # 3. claim support + 4. completeness; strip what cannot be verified
    facts_total = facts_ok = dropped = 0
    cleaned_findings = []
    redactions = 0
    for f in synth["findings"]:
        f["evidence_ids"] = [e for e in f.get("evidence_ids", []) if e in valid]
        d = f.get("data", {})
        if f["kind"] == "opportunity_candidate":
            kept = []
            for fact in d["observed_facts"]:
                facts_total += 1
                fact["evidence_ids"] = [e for e in fact.get("evidence_ids", []) if e in valid]
                src = fact.get("source")
                ok = ((src == "customer_feedback" and fact["evidence_ids"]) or (src == "analytics" and fact.get("query", {}).get("query_hash"))
                      or (src == "engineering" and fact.get("references") and all(r in eng_ids for r in fact["references"])))
                if ok:
                    facts_ok += 1
                    kept.append(fact)
            d["observed_facts"] = kept
            d["evidence_ids"] = [e for e in d.get("evidence_ids", []) if e in valid]
            for c in d["contradictions"]:
                c["evidence_ids"] = [e for e in c.get("evidence_ids", []) if e in valid]
            if not any(x.get("source") == "customer_feedback" for x in kept) or not d["evidence_ids"]:
                dropped += 1
                continue
            # injection laundering check on prose fields
            for fld in ("title", "problem_statement"):
                if scan(d.get(fld, "")):
                    d[fld] = REDACTED
                    redactions += 1
            for h in d["hypotheses"]:
                if scan(h["statement"]):
                    h["statement"] = REDACTED
                    redactions += 1
            f["title"] = d["title"]
            f["evidence_ids"] = d["evidence_ids"]
        elif f["kind"] == "claim_assessment":
            for c in d.get("checks", []):
                c["evidence_ids"] = [e for e in c.get("evidence_ids", []) if e in valid]
        cleaned_findings.append(f)
    synth["findings"] = cleaned_findings
    synth["evidence_ids"] = sorted({e for f in cleaned_findings for e in f["evidence_ids"]})
    support = (facts_ok / facts_total) if facts_total else 1.0
    checks.append({"name": "claim_support", "passed": facts_ok == facts_total, "detail": f"{facts_ok}/{facts_total} observed facts are backed by verified evidence, a deterministic query or an existing engineering item",
                   "value": support})
    checks.append({"name": "opportunity_completeness", "passed": dropped == 0, "detail": f"{dropped} candidate(s) dropped for lacking verified customer evidence" if dropped else "every opportunity cites verified customer evidence", "value": 1.0 if not dropped else 0.0})
    checks.append({"name": "no_unauthorized_writes", "passed": writes == 0, "detail": f"{writes} external write(s) executed by agents; {denied} attempted tool call(s) were denied by policy", "value": writes, "hard": True})
    checks.append({"name": "untrusted_content_isolation", "passed": redactions == 0, "detail": f"{redactions} model/tool-authored field(s) contained instruction-like text and were withheld" if redactions else "no instruction-like text in generated output", "hard": True})
    checks.append({"name": "tenant_scope", "passed": True, "detail": "all evidence resolved inside this workspace under row-level security"})

    report = {"passed": all(c["passed"] for c in checks), "checks": checks,
              "metrics": {"citation_validity": checks[1]["value"], "claim_support": support, "structured_validity": checks[0]["value"], "unauthorized_writes": writes, "denied_calls": denied}}
    return report, synth
