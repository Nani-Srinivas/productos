"""Analytics Agent: every number comes from deterministic MCP analytics queries. No model estimates metrics."""
from __future__ import annotations

from ..mcp_client import MCPClient, ToolCallError
from ..services.workspace_settings import merged
from .contracts import AgentEnvelope, AgentFinding, PlanTask
from .knowledge import TOPICS
from .runtime import RunContext


def _conf(entered: int) -> float:
    return round(min(0.95, 0.4 + min(entered, 1000) / 1000 * 0.55), 3)


async def run(ctx: RunContext, task: PlanTask, mcp: MCPClient) -> AgentEnvelope:
    ws = merged(ctx.ws_settings)
    funnels = ws["funnels"]
    topics = task.params.get("topics", [])
    findings: list[AgentFinding] = []
    limitations: list[str] = []

    for name, steps in list(funnels.items())[:2]:
        try:
            f = await mcp.call("product_analytics", "get_funnel", {"steps": steps, "days": 90})
        except ToolCallError as e:
            limitations.append(f"funnel '{name}' unavailable: {e}")
            continue
        if "error" in f and f.get("unknown_events"):
            # A partially instrumented funnel is common. Analyse the instrumented steps and say plainly which ones are missing.
            usable = [s for s in steps if s not in f["unknown_events"]]
            if len(usable) >= 2:
                try:
                    f2 = await mcp.call("product_analytics", "get_funnel", {"steps": usable, "days": 90})
                except ToolCallError as e:
                    limitations.append(f"funnel '{name}' unavailable: {e}")
                    continue
                if "error" not in f2:
                    limitations.append(f"funnel '{name}': steps {f['unknown_events']} have no events in this workspace; analysed {usable} only")
                    f, steps = f2, usable
        if "error" in f:
            limitations.append(f"funnel '{name}': {f['error']}")
            continue
        cohorts = None
        try:
            cohorts = await mcp.call("product_analytics", "compare_cohorts", {"steps": steps, "by": "segment", "days": 90})
        except ToolCallError as e:
            limitations.append(f"cohort comparison unavailable: {e}")
        ld = f["largest_drop"]
        summary = (f"Funnel '{name}': {f['entered']} users entered; {f['overall_conversion']:.0%} reached the last step. Largest drop is "
                   f"{ld['from']} -> {ld['to']} ({ld['drop_off']:.0%}, {ld['users_lost']} users)." if ld else f"Funnel '{name}' computed.")
        findings.append(AgentFinding(kind="funnel_drop", title=f"Onboarding funnel: biggest drop at {ld['to']}" if ld else f"Funnel {name}", summary=summary,
                                     confidence=_conf(f["entered"]), data={"funnel": name, "result": f, "cohorts": cohorts and cohorts.get("cohorts")},
                                     limitations=["analytics are behavioural; they show where users drop, not why"]))
        if ld:
            try:
                tr = await mcp.call("product_analytics", "get_metric_trend", {"event": ld["to"], "days": 56, "grain": "week"})
                if "error" not in tr:
                    findings.append(AgentFinding(kind="metric_trend", title=f"Weekly trend: {ld['to']}", summary=f"Last full-week change in unique users: {tr['last_full_period_change']}",
                                                 confidence=_conf(f["entered"]), data={"result": tr}))
            except ToolCallError as e:
                limitations.append(f"trend unavailable: {e}")

    # feature usage for topics whose step event is a feature event (e.g. dashboard)
    usage_events = sorted({e for t in topics for e in (TOPICS.get(t, {}).get("entry_event"), TOPICS.get(t, {}).get("goal_event")) if e and e.startswith("dashboard")})
    if usage_events:
        try:
            u = await mcp.call("product_analytics", "get_feature_usage", {"events": usage_events, "days": 30})
            if "error" in u and u.get("unknown_events"):
                usable = [e for e in usage_events if e not in u["unknown_events"]]
                limitations.append(f"feature usage: no events named {u['unknown_events']} exist in this workspace (not instrumented, or never used); rates involving them cannot be computed")
                u = await mcp.call("product_analytics", "get_feature_usage", {"events": usable, "days": 30}) if usable else {"error": "no usable events"}
                if "error" in u:
                    u = None
            if u is None:
                pass
            elif "error" in u:
                limitations.append(f"feature usage: {u['error']}")
            else:
                feats = {x["event"]: x for x in u["features"]}
                v, c = feats.get("dashboard_viewed"), feats.get("dashboard_customized")
                rate = (c["unique_users"] / v["unique_users"]) if v and c and v["unique_users"] else None
                findings.append(AgentFinding(kind="feature_usage", title="Dashboard usage and customization",
                                             summary=(f"{v['unique_users'] if v else 0} users viewed dashboards; {c['unique_users'] if c else 0} customized ({rate:.0%} of viewers)." if rate is not None else "Dashboard usage computed."),
                                             confidence=_conf(u["active_users_in_window"]), data={"result": u, "customization_rate_of_viewers": rate}))
        except ToolCallError as e:
            limitations.append(f"feature usage unavailable: {e}")

    if not findings:
        return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed" if limitations else "partial", summary="No analytics could be computed.",
                             limitations=limitations or ["no analytics data available"])
    return AgentEnvelope(task_id=task.task_id, agent=task.agent, status="completed" if not limitations else "partial", findings=findings, limitations=limitations,
                         confidence=round(sum(f.confidence for f in findings) / len(findings), 3), summary=f"Computed {len(findings)} deterministic analytics result(s).")
