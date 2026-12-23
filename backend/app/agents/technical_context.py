"""Technical Context Agent: finds existing engineering work and constraints. Explains feasibility; never sets priority."""
from __future__ import annotations

from ..mcp_client import MCPClient, ToolCallError
from ..services.nlp import jaccard
from .contracts import AgentEnvelope, AgentFinding, PlanTask
from .knowledge import TOPICS, label
from .runtime import RunContext

ACTIVE = {"in_progress", "in_review", "open", "todo", "merged"}


def _ref(i: dict) -> dict:
    return {"type": i["kind"], "id": i["external_id"], "title": i["title"], "status": i["status"], "url": i.get("url"), "labels": i.get("labels", [])}


async def run(ctx: RunContext, task: PlanTask, mcp: MCPClient) -> AgentEnvelope:
    limitations: list[str] = []
    topics = task.params.get("topics", [])
    queries = [(t, label(t) + " " + " ".join(k for k in (TOPICS.get(t, {}).get("priority_keywords") or []))) for t in topics] or [("general", task.params.get("search_query", ""))]
    findings: list[AgentFinding] = []
    for topic, q in queries[:3]:
        issues, prs = [], []
        try:
            issues = (await mcp.call("engineering", "search_issues", {"query": f"{q} {task.params.get('search_query','')}", "limit": 8}))["items"]
            prs = (await mcp.call("engineering", "search_pull_requests", {"query": q, "limit": 5}))["items"]
        except ToolCallError as e:
            limitations.append(f"engineering search unavailable for '{topic}': {e}")
            continue
        rel = [i for i in issues if any(w in (i["title"] + " " + " ".join(i["labels"])).lower() for w in [topic.split("_")[0]] + (TOPICS.get(topic, {}).get("priority_keywords") or [])[:2])] or issues[:3]
        rel_prs = [p for p in prs if jaccard(p["title"], q) > 0.0 or any(w in p["title"].lower() for w in topic.split("_"))][:3]
        dupes = [(a["external_id"], b["external_id"]) for n, a in enumerate(rel) for b in rel[n + 1:] if jaccard(a["title"], b["title"]) >= 0.5]
        in_flight = [i for i in rel if i["status"] in {"in_progress", "in_review"}] + [p for p in rel_prs if p["status"] in {"open", "in_review"}]
        shipped = [p for p in rel_prs if p["status"] == "merged"]
        if not rel and not rel_prs:
            findings.append(AgentFinding(kind="existing_work", title=f"No related engineering work found for {label(topic)}", summary="No matching issues or pull requests.",
                                         confidence=0.5, data={"topic": topic, "references": [], "in_flight": 0}, limitations=["absence of a matching issue does not prove no work exists"]))
            continue
        findings.append(AgentFinding(
            kind="existing_work", title=f"Existing engineering work related to {label(topic)}",
            summary=f"{len(rel)} related issue(s), {len(rel_prs)} related PR(s); {len(in_flight)} in flight, {len(shipped)} merged.",
            confidence=0.75, data={"topic": topic, "references": [_ref(i) for i in rel] + [_ref(p) for p in rel_prs], "in_flight": len(in_flight), "merged": len(shipped),
                                   "possible_duplicates": dupes, "bugs": [i["external_id"] for i in rel if "bug" in i["labels"]]},
            limitations=["relatedness is keyword-based; confirm with the owning team"]))
    try:
        rel_hist = (await mcp.call("engineering", "get_release_history", {"limit": 5}))["items"]
        if rel_hist:
            findings.append(AgentFinding(kind="release_context", title="Recent releases", summary="; ".join(f"{r['external_id']}: {r['body'][:80]}" for r in rel_hist[:3]),
                                         confidence=0.8, data={"references": [_ref(r) for r in rel_hist]}))
    except ToolCallError as e:
        limitations.append(f"release history unavailable: {e}")
    if not findings:
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed" if limitations else "partial", summary="No engineering context retrieved.", limitations=limitations or ["no engineering data"])
    return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="partial" if limitations else "completed", findings=findings, limitations=limitations,
                         confidence=round(sum(f.confidence for f in findings) / len(findings), 3), summary=f"Reviewed engineering context for {len(queries)} topic(s).")
