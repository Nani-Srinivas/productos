"""Opportunity & Experiment Agent (discovery half): combine specialist findings into opportunity candidates.

Facts, counts and scores are computed here in code. The LLM, when configured, may only (a) rephrase title/problem text
and (b) *suggest* strategic-alignment and feasibility inputs, which are blended at 30% and labelled `ai_suggested`.
The final score is always produced by services.scoring."""
from __future__ import annotations


from ..llm.gateway import LLMUnavailable
from ..services import scoring
from ..services.scoring import EvidenceStats, evidence_confidence, explain_ranking, quality_label
from ..services.workspace_settings import merged
from ..utils import clamp
from .common import prose_is_safe
from .contracts import AgentEnvelope, AgentFinding, InvestigationPlan, OpportunityNarrative, PlanTask
from .knowledge import TOPICS, label
from .runtime import RunContext

MIN_AFFECTED_RECORDS = 3
MIN_AFFECTED_CUSTOMERS = 2


def _drop_for(topic: str, an: list[AgentFinding]) -> tuple[float | None, dict | None]:
    step = TOPICS.get(topic, {}).get("step_event")
    if not step:
        return None, None
    for f in an:
        if f.kind != "funnel_drop":
            continue
        for st in f.data["result"]["steps"]:
            if st["step"] == step and st["drop_off_from_previous"] is not None and st["conversion_from_previous"] is not None:
                return st["drop_off_from_previous"], {"query": f.data["result"]["query"], "step": st, "entered": f.data["result"]["entered"]}
    return None, None


def _usage_rate(an: list[AgentFinding]) -> tuple[float | None, dict | None]:
    for f in an:
        if f.kind == "feature_usage":
            return f.data.get("customization_rate_of_viewers"), f.data["result"]["query"]
    return None, None


def _tech(topic: str, tc: list[AgentFinding]) -> dict | None:
    for f in tc:
        if f.kind == "existing_work" and f.data.get("topic") == topic:
            return f.data
    return None


def _score_inputs(topic, d, drop, tech, ws, conf, narrative: OpportunityNarrative | None) -> dict[str, dict]:
    aff, pop = d["affected"], d["population"]
    total = pop["total_customers"] or 1
    cust_share = aff["unique_customers"] / total
    arr = pop.get("affected_arr_share") or 0.0
    customer_impact = 100 * (0.4 * d["severity"] + 0.3 * pop["negative_share"] + 0.3 * min(1.0, cust_share / 0.25))
    if drop is not None:
        business, bexp = 100 * clamp(0.6 * min(1, arr / 0.4) + 0.4 * min(1, drop / 0.5)), f"{arr:.0%} of ARR affected, {drop:.0%} funnel drop-off at the related step"
    else:
        business, bexp = 100 * clamp(min(1, arr / 0.4)), f"{arr:.0%} of ARR affected; no funnel metric linked to this topic"
    prios = [p.lower() for p in ws["strategic_priorities"]]
    kws = TOPICS.get(topic, {}).get("priority_keywords", [])
    hits = [k for k in kws if any(k in p or p in k for p in prios)]
    strat = 100.0 if len(hits) >= 2 else 70.0 if hits else 30.0
    feas, fexp = 50.0, "no related engineering work found"
    if tech:
        feas = 50.0 + (20 if tech.get("in_flight") else 0) + (10 if tech.get("merged") else 0) - min(20, 10 * len(tech.get("bugs", [])))
        fexp = f"{tech.get('in_flight', 0)} in flight, {tech.get('merged', 0)} merged, {len(tech.get('bugs', []))} related bug(s)"
    ss, fs = "computed", "computed"
    sexp = f"matches strategic priorities: {', '.join(hits) or 'none'}"
    if narrative:
        if narrative.suggested_strategic_alignment is not None:
            strat, ss, sexp = 0.7 * strat + 0.3 * narrative.suggested_strategic_alignment, "ai_suggested", sexp + " (30% model suggestion)"
        if narrative.suggested_feasibility is not None:
            feas, fs, fexp = 0.7 * feas + 0.3 * narrative.suggested_feasibility, "ai_suggested", fexp + " (30% model suggestion)"
    return {
        "customer_impact": {"value": customer_impact, "source": "computed", "explanation": f"severity {d['severity']:.2f}, {pop['negative_share']:.0%} negative, {aff['unique_customers']} of {total} customers affected"},
        "business_impact": {"value": business, "source": "computed", "explanation": bexp},
        "strategic_alignment": {"value": strat, "source": ss, "explanation": sexp},
        "evidence_confidence": {"value": conf * 100, "source": "computed", "explanation": "data-quality score, not the probability of success"},
        "reach": {"value": 100 * min(1.0, cust_share / 0.30), "source": "computed", "explanation": f"{cust_share:.0%} of customers affected"},
        "implementation_feasibility": {"value": feas, "source": fs, "explanation": fexp},
    }


async def _narrative(ctx: RunContext, topic: str, d: dict) -> OpportunityNarrative | None:
    if ctx.llm.offline:
        return None
    try:
        obj, meta = await ctx.llm.structured(
            OpportunityNarrative, system="Write a concise opportunity title and problem statement for a product manager. State only what the facts support; do not invent numbers.",
            user=f"Topic: {label(topic)}\nThemes: {[(t['label'], t['records']) for t in d['themes']]}\nAffected customers: {d['affected']['unique_customers']}\nSegments: {d['affected']['segments']}",
            tier="primary", budget=ctx.budget, max_tokens=700)
        ctx.note_llm(meta)
        return obj if prose_is_safe(obj.model_dump()) else None
    except LLMUnavailable:
        ctx.degraded = True
        return None


async def synthesize(ctx: RunContext, task: PlanTask, plan: InvestigationPlan, env: dict[str, dict]) -> AgentEnvelope:
    ws = merged(ctx.ws_settings)
    by_agent: dict[str, list[AgentFinding]] = {}
    limitations: list[str] = []
    for e in env.values():
        e = AgentEnvelope.model_validate(e)
        by_agent.setdefault(e.agent, []).extend(e.findings)
        if e.status in {"failed", "partial", "skipped"}:
            limitations.append(f"{e.agent}: {e.status}" + (f" ({e.limitations[0]})" if e.limitations else ""))
        limitations.extend(l for l in e.limitations if l not in limitations)
    cv, an, tc, mk = (by_agent.get(k, []) for k in ("customer_voice", "analytics", "technical_context", "market_intelligence"))
    clusters = [f for f in cv if f.kind == "pain_point_cluster"]
    if not clusters:
        no_ev: list[AgentFinding] = []
        if plan.mode == "claim_check":  # a claim about something with no evidence must still be answered, explicitly, as "insufficient data"
            claim = claim_check(plan, [], an, tc)
            no_ev.append(AgentFinding(kind="claim_assessment", title=f"Claim check: {claim['claim']}", summary=claim["summary"], confidence=0.2, evidence_ids=[], data=claim))
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="partial", summary="No opportunities could be formed: no customer evidence available.",
                             limitations=limitations + ["opportunities require customer evidence"], findings=no_ev)

    candidates: list[dict] = []
    findings: list[AgentFinding] = []
    for f in clusters:
        d, topic = f.data, f.data["topic"]
        aff, pop = d["affected"], d["population"]
        if aff["records"] < MIN_AFFECTED_RECORDS or aff["unique_customers"] < MIN_AFFECTED_CUSTOMERS:
            limitations.append(f"'{label(topic)}' has too little independent evidence ({aff['records']} records, {aff['unique_customers']} customers) to form an opportunity")
            continue
        drop, drop_info = _drop_for(topic, an)
        usage, usage_q = _usage_rate(an) if topic == "dashboard" else (None, None)
        tech = _tech(topic, tc)
        contradictions = list(d["contradictions"])
        corroborated = False
        facts = [{"statement": f"{aff['unique_customers']} identified customers ({aff['records']} independent records, {pop['duplicates_removed']} duplicate(s) removed) report problems with {label(topic).lower()}"
                               + (f"; {aff['unknown_identity']} more record(s) have no customer identity" if aff["unknown_identity"] else ""),
                  "evidence_ids": f.evidence_ids, "source": "customer_feedback"}]
        if drop is not None:
            st = drop_info["step"]
            facts.append({"statement": f"{drop:.0%} of users who reached the previous funnel step did not reach '{st['step']}' ({st['users']} users completed it)",
                          "evidence_ids": [], "source": "analytics", "query": drop_info["query"]})
            if drop >= 0.15:
                corroborated = True
            else:
                contradictions.append({"statement": f"Complaint volume is not matched by behaviour: only {drop:.0%} drop-off at '{st['step']}'", "evidence_ids": []})
        if usage is not None:
            facts.append({"statement": f"{usage:.0%} of dashboard viewers customized their dashboard in the last 30 days", "evidence_ids": [], "source": "analytics", "query": usage_q})
            if usage >= 0.10:
                corroborated = True
            else:
                contradictions.append({"statement": f"Usage data shows low customization ({usage:.0%} of viewers), which does not strongly corroborate the requests", "evidence_ids": []})
        if tech and tech["references"]:
            facts.append({"statement": f"{len(tech['references'])} related engineering item(s): " + ", ".join(f"{r['id']} ({r['status']})" for r in tech["references"][:5]),
                          "evidence_ids": [], "source": "engineering", "references": [r["id"] for r in tech["references"]]})
        if pop["quarantined"]:
            contradictions.append({"statement": f"{pop['quarantined']} record(s) were quarantined for instruction-like content and excluded", "evidence_ids": []})

        recent = pop["last_30d"] / max(1, pop["last_30d"] + pop["prev_30d"])
        conf, parts = evidence_confidence(EvidenceStats(
            total_records=aff["records"], unique_customers=aff["unique_customers"], source_types=int(aff["feedback_records"] > 0) + int(aff["ticket_records"] > 0) + int(drop_info is not None or usage is not None),
            has_quantitative=corroborated, recent_share=recent, contradiction_count=len(contradictions), injection_flagged=pop["quarantined"],
            unknown_customer_share=aff["unknown_identity"] / aff["records"]))
        narrative = await _narrative(ctx, topic, d)
        inputs = _score_inputs(topic, d, drop, tech, ws, conf, narrative)
        method = ws["scoring"]["method"]
        if method == "rice":
            score, breakdown = scoring.rice_from_inputs(inputs, aff["unique_customers"])
        else:
            score, breakdown = scoring.weighted_score(inputs, ws["scoring"]["weights"])
        top_theme = d["themes"][0] if d["themes"] else None
        hypotheses = [{"statement": (narrative.hypotheses[0] if narrative and narrative.hypotheses else TOPICS.get(topic, {}).get("hypothesis", f"{label(topic)} may be causing friction.")),
                       "status": "unvalidated", "needs": TOPICS.get(topic, {}).get("needs", "Further investigation")}]
        if top_theme and top_theme["label"] not in {"General", "Other"}:
            hypotheses.append({"statement": f"Most-cited cause: {top_theme['label'].lower()} ({top_theme['records']} records). Causality is not established.", "status": "unvalidated", "needs": "Confirm via interviews or step-level error data"})
        title = narrative.title if narrative else TOPICS.get(topic, {}).get("title", f"Customers report problems with {label(topic).lower()}")
        problem = narrative.problem_statement if narrative else TOPICS.get(topic, {}).get("problem", "")
        seg_total = max(1, aff["unique_customers"])
        cand = {
            "fingerprint": f"topic:{topic}", "topic": topic, "title": title, "problem_statement": problem, "observed_facts": facts, "hypotheses": hypotheses, "contradictions": contradictions,
            "affected_segments": [{"segment": s, "customers": n, "share": round(n / seg_total, 3)} for s, n in sorted(aff["segments"].items(), key=lambda x: -x[1])],
            "scope": {"unique_customers": aff["unique_customers"], "total_records": aff["records"], "duplicate_records_removed": pop["duplicates_removed"], "arr_share": pop.get("affected_arr_share"),
                      "funnel_drop_pct": round(drop * 100, 1) if drop is not None else None, "unknown_identity_records": aff["unknown_identity"], "customer_share": round(aff["unique_customers"] / pop["total_customers"], 4)},
            "score_inputs": inputs, "scoring_method": method, "score": score, "score_breakdown": breakdown, "evidence_confidence": conf, "evidence_confidence_parts": parts,
            "evidence_quality": quality_label(conf), "evidence_ids": f.evidence_ids,
            "needs_review": bool(contradictions) or quality_label(conf) == "low" or aff["unknown_identity"] / aff["records"] > 0.3,
            "finding_kinds": ["pain_point_cluster"], "rank_explanation": "",
        }
        candidates.append(cand)

    candidates.sort(key=lambda c: -c["score"])
    for i, c in enumerate(candidates):
        c["rank"] = i + 1
        c["rank_explanation"] = (explain_ranking(c, candidates[i + 1]) if i + 1 < len(candidates) else "Lowest-ranked candidate in this investigation" if len(candidates) > 1 else "Only candidate in this investigation")
        findings.append(AgentFinding(kind="opportunity_candidate", title=c["title"], summary=f"Score {c['score']} ({c['scoring_method']}); evidence {c['evidence_quality']}",
                                     confidence=c["evidence_confidence"], evidence_ids=c["evidence_ids"], data=c))

    claim = claim_check(plan, clusters, an, tc) if plan.mode == "claim_check" else None
    if claim:
        findings.append(AgentFinding(kind="claim_assessment", title=f"Claim check: {claim['claim']}", summary=claim["summary"], confidence=0.9 if claim["verdict"] != "insufficient_data" else 0.2,
                                     evidence_ids=sorted({e for c in claim["checks"] for e in c["evidence_ids"]}), data=claim))
    status = "completed" if candidates else "partial"
    return AgentEnvelope(task_id=task.task_id, agent=task.agent, status=status, findings=findings, limitations=limitations, evidence_ids=sorted({e for f in findings for e in f.evidence_ids}),
                         confidence=round(sum(c["evidence_confidence"] for c in candidates) / len(candidates), 3) if candidates else 0.0,
                         summary=f"Generated {len(candidates)} ranked opportunit{'y' if len(candidates) == 1 else 'ies'}." + (f" Claim verdict: {claim['verdict']}." if claim else ""))


def claim_check(plan: InvestigationPlan, clusters: list[AgentFinding], an: list[AgentFinding], tc: list[AgentFinding]) -> dict | None:
    """Challenge a PM's claim (e.g. '80% of customers requested a dashboard redesign') with deterministic checks."""
    claim_text = plan.question
    topic = (plan.topics or [None])[0]
    cl = next((c for c in clusters if c.data["topic"] == topic), None)
    if cl is None:
        return {"claim": claim_text, "verdict": "insufficient_data", "checks": [], "summary": "No customer evidence was found for the topic in the claim."}
    d = cl.data
    pop, aff = d["population"], d["affected"]
    total = pop["total_customers"] or 1
    claimed = (plan.claim or {}).get("percent")
    actual_customers = aff["unique_customers"] / total
    checks: list[dict] = []
    ev = cl.evidence_ids
    # 1 records vs unique customers vs claimed share
    c1_pass = None if claimed is None else abs(actual_customers * 100 - claimed) <= 10
    checks.append({"name": "Unique customers vs feedback records", "result": f"{aff['records']} records come from {aff['unique_customers']} unique customers = {actual_customers:.0%} of {total} customers"
                   + (f" (claim: {claimed:.0f}%)" if claimed is not None else "") + f"; {pop['duplicates_removed']} duplicate(s) removed", "passed": c1_pass, "evidence_ids": ev[:50]})
    # 2 segment concentration
    segs = aff["segments"]
    top_seg, top_n = (max(segs.items(), key=lambda x: x[1]) if segs else (None, 0))
    conc = top_n / aff["unique_customers"] if aff["unique_customers"] else 0
    checks.append({"name": "Segment concentration", "result": (f"{conc:.0%} of requesting customers are {top_seg}; they represent {pop.get('affected_arr_share') or 0:.0%} of ARR but only {actual_customers:.0%} of customers" if top_seg else "no segment data"),
                   "passed": None if not top_seg else conc < 0.7, "evidence_ids": []})
    # 3 usage
    rate, _ = _usage_rate(an)
    checks.append({"name": "Usage data supports demand", "result": (f"{rate:.0%} of dashboard viewers customized their layout in 30 days" if rate is not None else "no usage data available for this feature"),
                   "passed": None if rate is None else rate >= 0.10, "evidence_ids": []})
    # 4 contrary evidence
    contra = d["contradictions"]
    n_contra = sum(len(c["evidence_ids"]) for c in contra)
    checks.append({"name": "Customers who prefer the current design", "result": (contra[0]["statement"] if contra else "no contrary evidence found"), "passed": not contra, "evidence_ids": [e for c in contra for e in c["evidence_ids"]][:25]})
    # 5 already addressed
    t = _tech(topic, tc)
    checks.append({"name": "Already being addressed?", "result": (f"{t['in_flight']} related item(s) in flight, {t['merged']} merged: " + ", ".join(r["id"] for r in t["references"][:4]) if t and t["references"] else "no related engineering work found"),
                   "passed": None, "evidence_ids": []})
    decisive = [c["passed"] for c in checks[:3] if c["passed"] is not None]
    if not decisive:
        verdict = "insufficient_data"
    elif all(decisive) and not n_contra:
        verdict = "supported"
    elif c1_pass is False or not any(decisive):  # the headline number itself is off by more than 10 points
        verdict = "not_supported"
    else:
        verdict = "partially_supported"
    summary = {"supported": "The claim is supported by the available evidence.", "partially_supported": "The claim is only partly supported: see failed checks.",
               "not_supported": "The claim is not supported by customer reach, concentration or usage data.", "insufficient_data": "There is not enough data to evaluate the claim."}[verdict]
    return {"claim": claim_text, "verdict": verdict, "checks": checks, "summary": summary}
