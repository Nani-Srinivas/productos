"""Investigation orchestrator (LangGraph).

START -> plan -> [agent x N in parallel via Send] -> synthesize -> gate -> finalize -> END

* The plan is created once and stored in graph state; on resume the `plan` node is a no-op.
* Specialists run concurrently; each completes (or fails) independently and is checkpointed with the superstep.
* Missing data sources produce `skipped` envelopes with a limitation. Results are never invented.
* The graph holds only serialisable state. Runtime objects (DB, MCP client, budget) live in `config.configurable.run_ctx`."""
from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from sqlalchemy import func, select, update

from ..config import settings
from ..db import tenant_session
from ..llm.gateway import BudgetTracker, LLMUnavailable
from ..mcp_client import MCPClient
from ..models import AgentRun, AnalyticsEvent, EngItem, Investigation, MarketSource, Signal, Workspace
from ..services.nlp import query_terms, topics_for
from ..services.workspace_settings import merged
from ..utils import utcnow
from . import analytics_agent, checkpointer, customer_voice, gate as gate_mod, market_intel, opportunity, persist, technical_context
from .contracts import AgentEnvelope, InvestigationPlan, PlanHints, PlanTask
from .knowledge import CLAIM_RE, TOPICS
from .runtime import RunContext, execute_agent

log = logging.getLogger(__name__)

AGENT_FNS = {"customer_voice": customer_voice.run, "analytics": analytics_agent.run, "technical_context": technical_context.run, "market_intelligence": market_intel.run}
_crash_counts: dict[str, int] = {}


class WorkflowCrash(RuntimeError):
    """Injected by tests to simulate a worker dying between supersteps."""


def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


class InvState(TypedDict, total=False):
    plan: dict
    envelopes: Annotated[dict, _merge]
    synth: dict
    gate: dict
    opportunity_ids: list[str]


# --------------------------------------------------------------------------- context
async def make_ctx(org_id: uuid.UUID, investigation_id: uuid.UUID, faults: dict | None = None) -> RunContext:
    async with tenant_session(org_id) as s:
        inv = await s.get(Investigation, investigation_id)
        ws = await s.get(Workspace, inv.workspace_id)
        budget = BudgetTracker(used_tokens=inv.tokens_used, cost_usd=inv.cost_usd)
        ws_id, user_id, wsettings = inv.workspace_id, inv.created_by, merged(ws.settings)
    mcp = MCPClient(org_id=org_id, workspace_id=ws_id, actor="system:orchestrator", agent="orchestrator", investigation_id=investigation_id, faults=faults)
    return RunContext(org_id=org_id, ws_id=ws_id, investigation_id=investigation_id, user_id=user_id, ws_settings=wsettings, mcp=mcp, budget=budget, faults=faults or {})


def _ctx(config) -> RunContext:
    return config["configurable"]["run_ctx"]


# --------------------------------------------------------------------------- planning
async def _availability(ctx: RunContext) -> dict[str, int]:
    async with tenant_session(ctx.org_id) as s:
        q = lambda m, *c: s.execute(select(func.count()).select_from(m).where(m.workspace_id == ctx.ws_id, *c))  # noqa: E731
        return {"feedback": (await q(Signal)).scalar_one(), "events": (await q(AnalyticsEvent)).scalar_one(),
                "engineering": (await q(EngItem)).scalar_one(), "market": (await q(MarketSource, MarketSource.approved.is_(True))).scalar_one()}


async def build_plan(ctx: RunContext, question: str) -> InvestigationPlan:
    topics = [t for t in topics_for(question) if t in TOPICS]
    intent = "standard"
    if not ctx.llm.offline:
        try:
            hints, meta = await ctx.llm.structured(PlanHints, system="Map the product question to topic keys from: " + ", ".join(TOPICS) + ". intent=claim_check if the question asserts a statistic to verify.",
                                                   user=question, tier="fast", budget=ctx.budget, max_tokens=200)
            ctx.note_llm(meta)
            topics = list(dict.fromkeys(topics + [t for t in hints.topics if t in TOPICS]))
            intent = hints.intent
        except LLMUnavailable:
            ctx.degraded = True
    m = CLAIM_RE.search(question)
    asserts = bool(m) and bool(re.search(r"request|ask|want|demand|customers|users|say|said|because|prioriti", question, re.I))
    mode = "claim_check" if topics and (asserts or intent == "claim_check") else "standard"
    claim = {"percent": float(m.group(1))} if m and mode == "claim_check" else ({} if mode == "claim_check" else None)
    avail = await _availability(ctx)
    params = {"topics": topics, "search_query": " ".join(query_terms(question, 10))}
    tasks: list[PlanTask] = []
    notes: list[str] = []

    def add(tid: str, agent: str, objective: str, need: str | None) -> None:
        p = dict(params)
        if need and avail.get(need, 0) == 0:
            p["skip_reason"] = f"no {need} data connected to this workspace"
            notes.append(f"{agent} skipped: {p['skip_reason']}")
        tasks.append(PlanTask(task_id=tid, agent=agent, objective=objective, params=p))

    add("t1", "customer_voice", "Retrieve and cluster relevant customer feedback and support tickets", "feedback")
    add("t2", "analytics", "Compute funnels, cohorts and usage with deterministic queries", "events")
    add("t3", "technical_context", "Find related engineering issues, pull requests and releases", "engineering")
    if settings.enable_market_intel:
        add("t4", "market_intelligence", "Check approved competitor sources for related capabilities", "market")
    tasks.append(PlanTask(task_id="t5", agent="opportunity_experiment", objective="Combine findings into ranked, scored opportunities",
                          depends_on=[t.task_id for t in tasks], params=params))
    return InvestigationPlan(mode=mode, question=question, topics=topics, search_query=params["search_query"], claim=claim, tasks=tasks[: settings.max_plan_tasks], notes=notes)


# --------------------------------------------------------------------------- nodes
async def plan_node(state: InvState, config) -> dict:
    if state.get("plan"):
        return {}
    ctx = _ctx(config)
    async with tenant_session(ctx.org_id) as s:
        question = (await s.get(Investigation, ctx.investigation_id)).question
    t0 = time.time()
    plan = await build_plan(ctx, question)
    async with tenant_session(ctx.org_id) as s:
        await s.execute(update(Investigation).where(Investigation.id == ctx.investigation_id).values(plan=plan.model_dump()))
        stmt = (__import__("sqlalchemy.dialects.postgresql", fromlist=["insert"]).insert(AgentRun)
                .values(organization_id=ctx.org_id, investigation_id=ctx.investigation_id, task_key="plan", agent_name="orchestrator", status="completed",
                        summary=f"Created {len(plan.tasks)} investigation tasks ({plan.mode} mode)", duration_ms=int((time.time() - t0) * 1000), finished_at=utcnow(),
                        limitations=plan.notes, tool_calls=0)
                .on_conflict_do_nothing())
        await s.execute(stmt)
    return {"plan": plan.model_dump()}


def fan_out(state: InvState):
    specialists = [t for t in state["plan"]["tasks"] if t["agent"] != "opportunity_experiment"]
    done = set(state.get("envelopes", {}))
    todo = [t for t in specialists if t["task_id"] not in done]
    return [Send("agent", {"task": t}) for t in todo] or "synthesize"


async def agent_node(payload: dict, config) -> dict:
    ctx = _ctx(config)
    task = PlanTask.model_validate(payload["task"])
    if task.params.get("skip_reason"):
        reason = task.params["skip_reason"]
        env = AgentEnvelope(task_id=task.task_id, agent=task.agent, status="skipped", summary=f"Skipped: {reason}", limitations=[reason])
        from .runtime import _upsert_run
        await _upsert_run(ctx, task, status="skipped", summary=env.summary, limitations=env.limitations, finished_at=utcnow(), duration_ms=0)
        return {"envelopes": {task.task_id: env.model_dump()}}
    env = await execute_agent(ctx, task, AGENT_FNS[task.agent])
    return {"envelopes": {task.task_id: env.model_dump()}}


async def synthesize_node(state: InvState, config) -> dict:
    ctx = _ctx(config)
    if state.get("synth"):
        return {}
    fault = ctx.faults.get("workflow.crash_before_synthesis")
    key = str(ctx.investigation_id)
    if settings.enable_fault_injection and fault and _crash_counts.get(key, 0) < fault.get("times", 1):
        _crash_counts[key] = _crash_counts.get(key, 0) + 1
        raise WorkflowCrash("injected crash before synthesis")
    plan = InvestigationPlan.model_validate(state["plan"])
    task = next(t for t in plan.tasks if t.agent == "opportunity_experiment")

    async def fn(c: RunContext, t: PlanTask, _mcp: MCPClient) -> AgentEnvelope:
        return await opportunity.synthesize(c, t, plan, state.get("envelopes", {}))

    env = await execute_agent(ctx, task, fn)
    return {"synth": env.model_dump()}


async def gate_node(state: InvState, config) -> dict:
    ctx = _ctx(config)
    if state.get("gate"):
        return {}
    t0 = time.time()
    report, cleaned = await gate_mod.run_gate(ctx.org_id, ctx.ws_id, ctx.investigation_id, state.get("envelopes", {}), state["synth"])
    async with tenant_session(ctx.org_id) as s:
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        vals = dict(status="passed" if report["passed"] else "failed", summary="; ".join(c["detail"] for c in report["checks"] if not c["passed"]) or "All checks passed: sources, citations and permissions verified",
                    duration_ms=int((time.time() - t0) * 1000), finished_at=utcnow(), limitations=[], tool_calls=0)
        await s.execute(pg_insert(AgentRun).values(organization_id=ctx.org_id, investigation_id=ctx.investigation_id, task_key="gate", agent_name="policy_gate", **vals)
                        .on_conflict_do_update(index_elements=["investigation_id", "task_key"], set_=vals))
    return {"gate": report, "synth": cleaned}


async def finalize_node(state: InvState, config) -> dict:
    ctx = _ctx(config)
    envs, synth, gate = state.get("envelopes", {}), state["synth"], state["gate"]
    limitations: list[str] = []
    for e in list(envs.values()) + [synth]:
        for l in e.get("limitations", []):
            if l not in limitations:
                limitations.append(l)
    for c in gate["checks"]:
        if not c["passed"]:
            limitations.append(f"gate: {c['detail']}")
    if ctx.degraded:
        limitations.append("language-model features were unavailable; deterministic fallbacks were used for prose")
    hard_fail = any(e["status"] in {"failed", "skipped"} for e in list(envs.values()) + [synth])
    claim = next((f["data"] for f in synth["findings"] if f["kind"] == "claim_assessment"), None)
    async with tenant_session(ctx.org_id) as s:
        opp_ids = await persist.persist_results(s, ctx.org_id, ctx.ws_id, ctx.investigation_id, envs, synth, gate)
        inv = await s.get(Investigation, ctx.investigation_id)
        status = "failed" if (not opp_ids and not claim and hard_fail) else "partial" if (hard_fail or not gate["passed"]) else "completed"
        inv.status, inv.finished_at, inv.limitations, inv.gate = status, utcnow(), limitations, gate
        inv.result = {"claim_assessment": claim, "opportunity_ids": [str(o) for o in opp_ids], "summary": synth.get("summary", "")}
        inv.tokens_used, inv.cost_usd = ctx.budget.used_tokens, ctx.budget.cost_usd
        inv.error = None
    return {"opportunity_ids": [str(o) for o in opp_ids]}


def build_graph():
    g = StateGraph(InvState)
    g.add_node("plan", plan_node)
    g.add_node("agent", agent_node)
    g.add_node("synthesize", synthesize_node)
    g.add_node("gate", gate_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fan_out, ["agent", "synthesize"])
    g.add_edge("agent", "synthesize")
    g.add_edge("synthesize", "gate")
    g.add_edge("gate", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer.get())


_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def reset_graph() -> None:
    global _graph
    _graph = None


# --------------------------------------------------------------------------- job entrypoint
async def run_investigation(org_id: uuid.UUID, investigation_id: uuid.UUID, faults: dict | None = None) -> None:
    """Start or resume an investigation. Safe to call repeatedly: completed agents are not re-run."""
    await checkpointer.init()
    async with tenant_session(org_id) as s:
        inv = await s.get(Investigation, investigation_id)
        if inv.status in {"completed", "partial"}:
            return
        inv.status, inv.error = "running", None
        inv.started_at = inv.started_at or utcnow()
        thread_id = inv.thread_id
    ctx = await make_ctx(org_id, investigation_id, faults)
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id, "run_ctx": ctx}, "recursion_limit": settings.graph_recursion_limit}
    snap = await graph.aget_state(config)
    graph_input = None if (snap and snap.next) else {"envelopes": {}}
    try:
        await asyncio.wait_for(graph.ainvoke(graph_input, config), settings.investigation_deadline_seconds)
    except asyncio.TimeoutError:
        await _fail(org_id, investigation_id, f"investigation exceeded its {int(settings.investigation_deadline_seconds)}s deadline; resumable", ctx)
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("investigation %s failed", investigation_id)
        await _fail(org_id, investigation_id, f"{type(e).__name__}: {str(e)[:300]}", ctx)
        raise


async def _fail(org_id, investigation_id, msg: str, ctx: RunContext) -> None:
    async with tenant_session(org_id) as s:
        inv = await s.get(Investigation, investigation_id)
        inv.status, inv.error = "failed", msg
        inv.tokens_used, inv.cost_usd = ctx.budget.used_tokens, ctx.budget.cost_usd
