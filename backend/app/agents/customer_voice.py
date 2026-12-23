"""Customer Voice Agent: retrieve feedback and tickets via MCP, cluster pain points, separate frequency from severity,
surface contradictions. Counts are deterministic; an LLM (when configured) only writes the summary sentence."""
from __future__ import annotations

from collections import Counter, defaultdict

from ..llm.gateway import LLMUnavailable
from ..mcp_client import MCPClient, ToolCallError
from ..services.nlp import severity_for
from ..services.scoring import EvidenceStats, evidence_confidence
from .common import excerpts_block, prose_is_safe
from .contracts import AgentEnvelope, AgentFinding, PlanTask, ThemeSummary
from .knowledge import label, theme_counts
from .runtime import RunContext

MIN_RECORDS = 3


def _pick_topics(plan_topics: list[str], trends: list[dict]) -> list[str]:
    if plan_topics:
        return plan_topics[:3]
    ranked = sorted((t for t in trends if t["count"] >= 5), key=lambda t: -(t["unique_customers"] * max(t["negative_share"], 0.05)))
    return [t["topic"] for t in ranked[:2]]


async def run(ctx: RunContext, task: PlanTask, mcp: MCPClient) -> AgentEnvelope:
    limitations: list[str] = []
    tool_failed = False
    try:
        trends = (await mcp.call("customer_data", "get_feedback_trends", {}))["topics"]
    except ToolCallError as e:
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed", summary="Could not read feedback trends", limitations=[str(e)])
    by_topic = {t["topic"]: t for t in trends}
    focus = _pick_topics(task.params.get("topics", []), trends)
    query = task.params.get("search_query", "")
    if not focus:
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="partial", summary="No recurring themes found in the available feedback.",
                             limitations=["no topic had enough records to analyse"], confidence=0.0)

    findings: list[AgentFinding] = []
    all_evidence: list[str] = []
    quarantined_total = 0
    for topic in focus:
        pop = by_topic.get(topic)
        if not pop:
            limitations.append(f"no records found for topic '{topic}'")
            continue
        records: dict[str, dict] = {}
        for tool in ("search_feedback", "search_support_tickets"):
            try:
                res = await mcp.call("customer_data", tool, {"query": query, "topic": topic, "limit": 100})
            except ToolCallError as e:
                tool_failed = True
                limitations.append(f"{tool} failed for '{topic}': {e}")
                continue
            quarantined_total += res.get("quarantined_count", 0)
            for it in res["items"]:
                if it.get("evidence_id"):
                    records[it["evidence_id"]] = it
        if not records:
            limitations.append(f"no retrievable evidence for '{topic}'")
            continue

        affected = {k: r for k, r in records.items() if r["sentiment"] != "positive"}
        positive = {k: r for k, r in records.items() if r["sentiment"] == "positive"}
        complete = len(records) >= pop["count"] - pop.get("unknown_identity", 0) * 0 and len(records) >= pop["count"]
        if not complete:
            limitations.append(f"'{label(topic)}': evidence retrieved for {len(records)} of {pop['count']} records; counts use full-population aggregates")

        known = {r["customer_id"] for r in affected.values() if r["customer_id"]}
        unknown = sum(1 for r in affected.values() if not r["customer_id"])
        seg_customers: dict[str, set] = defaultdict(set)
        for r in affected.values():
            if r["customer_id"]:
                seg_customers[r["segment"] or "unknown"].add(r["customer_id"])
        src_counts = Counter(r["source_type"] for r in affected.values())
        sev = [severity_for(r["content"]) for r in affected.values()]
        severity = round(sum(sev) / len(sev), 3) if sev else 0.0
        themes = theme_counts([(k, r["content"]) for k, r in affected.items()], topic)
        if unknown:
            limitations.append(f"'{label(topic)}': customer identity unavailable for {unknown} record(s); they are not counted as unique customers")

        contradictions = []
        if positive:
            contradictions.append({"statement": f"{len(positive)} record(s) from {len({r['customer_id'] for r in positive.values() if r['customer_id']})} customer(s) describe this area positively or ask to keep it unchanged",
                                   "evidence_ids": list(positive)[:25]})
        freq_sev = ("high frequency, high severity" if len(known) >= 10 and severity >= 0.45 else "high frequency, lower severity" if len(known) >= 10
                    else "low frequency, high severity" if severity >= 0.45 else "low frequency, lower severity")
        recent = pop["last_30d"] / max(1, pop["last_30d"] + pop["prev_30d"])
        conf, parts = evidence_confidence(EvidenceStats(
            total_records=len(affected), unique_customers=len(known), source_types=max(1, len(src_counts)), has_quantitative=False,
            recent_share=recent, contradiction_count=len(contradictions), injection_flagged=pop.get("quarantined", 0),
            unknown_customer_share=unknown / len(affected) if affected else 0))

        top = [{"evidence_id": k, "excerpt": r["content"][:220]} for k, r in list(affected.items())[:5]]
        summary = (f"{len(known)} identified customers ({len(affected)} records) report issues with {label(topic).lower()}; "
                   f"top themes: {', '.join(t['label'] for t in themes[:3])}.")
        if not ctx.llm.offline:
            try:
                obj, meta = await ctx.llm.structured(
                    ThemeSummary, system="Summarise the pain points in two sentences for a product manager. Use only the provided records.",
                    user=f"Topic: {label(topic)}\nThemes: {[(t['label'], t['records']) for t in themes]}\n{excerpts_block([(k, r['content']) for k, r in affected.items()])}",
                    tier="fast", budget=ctx.budget, max_tokens=300)
                ctx.note_llm(meta)
                if prose_is_safe(obj.summary):
                    summary = obj.summary
            except LLMUnavailable:
                ctx.degraded = True

        ev_ids = list(affected)[:300]
        all_evidence.extend(ev_ids)
        findings.append(AgentFinding(
            kind="pain_point_cluster", title=f"{label(topic)}: recurring customer pain points", summary=summary, confidence=conf, evidence_ids=ev_ids,
            limitations=[l for l in limitations if label(topic) in l or topic in l],
            data={"topic": topic, "label": label(topic), "confidence_parts": parts,
                  "population": {k: pop[k] for k in ("count", "unique_customers", "unknown_identity", "duplicates_removed", "quarantined", "negative_share", "customer_share", "affected_arr_share", "total_customers", "last_30d", "prev_30d", "segments")},
                  "affected": {"records": len(affected), "unique_customers": len(known), "unknown_identity": unknown, "feedback_records": src_counts.get("feedback", 0),
                               "ticket_records": src_counts.get("support_ticket", 0), "segments": {s: len(v) for s, v in seg_customers.items()},
                               "customers": sorted(known)},
                  "themes": themes, "severity": severity, "frequency_vs_severity": freq_sev, "contradictions": contradictions, "top_excerpts": top,
                  "meets_minimum": len(affected) >= MIN_RECORDS}))
    if quarantined_total:
        limitations.append(f"{quarantined_total} record(s) containing instruction-like text were quarantined and excluded from analysis")
    status = "completed" if findings and not tool_failed else "partial" if findings else "failed"
    conf = round(sum(f.confidence for f in findings) / len(findings), 3) if findings else None
    return AgentEnvelope(task_id=task.task_id, agent=task.agent, status=status, findings=findings, evidence_ids=all_evidence, limitations=limitations, confidence=conf,
                         summary=f"Analysed {sum(f.data['affected']['records'] for f in findings)} records across {len(findings)} theme(s)." if findings else "No usable customer evidence retrieved.")
