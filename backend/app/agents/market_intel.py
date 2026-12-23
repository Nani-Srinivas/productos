"""Market Intelligence Agent: approved public sources only, always with URL and publication date.
If nothing relevant and fresh exists it says so (status `partial`) instead of speculating."""
from __future__ import annotations

from ..mcp_client import MCPClient, ToolCallError
from .contracts import AgentEnvelope, AgentFinding, PlanTask
from .knowledge import label
from .runtime import RunContext


async def run(ctx: RunContext, task: PlanTask, mcp: MCPClient) -> AgentEnvelope:
    topics = task.params.get("topics", [])
    q = " ".join(label(t) for t in topics) or task.params.get("search_query", "")
    try:
        res = await mcp.call("market_intelligence", "search_market_sources", {"query": q, "limit": 8})
    except ToolCallError as e:
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed", summary="Market sources unavailable", limitations=[str(e)])
    items = res["items"]
    fresh = [i for i in items if not i["stale"]]
    if not fresh:
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="partial", summary="Insufficient verified competitor information.",
                             limitations=["no approved, recent market source matched this question" if not items else "matching market sources are stale"], confidence=0.0)
    comps = sorted({i["competitor"] for i in fresh})
    try:
        matrix = await mcp.call("market_intelligence", "compare_product_features", {"competitors": comps})
    except ToolCallError:
        matrix = None
    refs = [{"source_id": i["source_id"], "competitor": i["competitor"], "title": i["title"], "url": i["url"], "published_at": i["published_at"]} for i in fresh]
    f = AgentFinding(kind="competitor_features", title=f"Competitor context for {label(topics[0]) if topics else 'this question'}",
                     summary=f"{len(fresh)} approved source(s) from {', '.join(comps)} mention related capabilities.", confidence=0.55,
                     data={"references": refs, "matrix": matrix}, limitations=["documented capabilities only; not verified in product", "vendor pages are marketing material"])
    return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="completed", findings=[f], confidence=0.55, limitations=f.limitations, summary=f.summary)
