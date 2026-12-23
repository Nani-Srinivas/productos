"""Experiment Designer workflow (second half of the Opportunity & Experiment agent).

load -> baseline (deterministic analytics via MCP) -> draft (template; LLM may polish prose) -> design (sample size, window,
success criteria) -> validate -> persist(awaiting_review) -> INTERRUPT (human review) -> finish

The graph pauses with LangGraph `interrupt` until a PM approves or rejects. Approval never writes externally: it creates a
*pending* Approval for the issue-creation payload, which a human must approve separately after seeing the exact payload."""
from __future__ import annotations

import logging
import math
import uuid
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import delete, select

from ..audit import audit
from ..db import tenant_session
from ..llm.gateway import BudgetTracker, LLMUnavailable, get_gateway
from ..mcp_client import MCPClient, ToolCallError
from ..models import Evidence, Experiment, ExperimentMetric, Opportunity, OpportunityEvidence
from ..services import approvals, stats
from . import checkpointer
from .common import prose_is_safe
from .contracts import ExperimentText
from .knowledge import TOPICS, label

log = logging.getLogger(__name__)
DEFAULT_MDE = 0.10
ALPHA, POWER = 0.05, 0.80


class ExpState(TypedDict, total=False):
    org_id: str
    experiment_id: str
    review: dict


# --------------------------------------------------------------------------- pure helpers
def validate_plan(exp: dict, primary: dict | None, guardrails: list[dict], sample: dict | None, criteria: dict) -> dict:
    issues: list[str] = []
    if not exp.get("hypothesis", "").strip():
        issues.append("hypothesis is empty")
    if not exp.get("control", "").strip() or not exp.get("variant", "").strip() or exp.get("control", "").strip() == exp.get("variant", "").strip():
        issues.append("control and variant must both be defined and differ")
    if not exp.get("target_population", "").strip():
        issues.append("target population is empty")
    if not primary:
        issues.append("no primary metric")
    elif primary.get("baseline") is None:
        issues.append("primary metric has no measured baseline; instrument the events before running")
    if not guardrails:
        issues.append("at least one guardrail metric is required")
    if sample is None:
        issues.append("sample size could not be estimated (baseline unavailable)")
    else:
        if sample.get("estimated_days") and sample["estimated_days"] > 90:
            issues.append(f"estimated {sample['estimated_days']} days to reach the required sample; traffic is too low for this effect size")
    if int(exp.get("measurement_window_days", 0)) < 7:
        issues.append("measurement window should be at least 7 days (one full weekly cycle)")
    if not criteria.get("min_relative_lift") or not criteria.get("alpha"):
        issues.append("success criteria (alpha and minimum relative lift) must be fixed before launch")
    return {"passed": not issues, "issues": issues}


def design_numbers(baseline: float | None, entered_28d: int | None, mde: float = DEFAULT_MDE) -> tuple[dict | None, int]:
    if not baseline or baseline <= 0 or baseline >= 1:
        return None, 14
    n = stats.sample_size_two_proportions(baseline, mde, ALPHA, POWER)
    per_day = (entered_28d or 0) / 28
    est_days = math.ceil(2 * n / per_day) if per_day > 0 else None
    window = max(14, math.ceil(est_days / 7) * 7) if est_days else 14
    return {"per_variant": n, "total": 2 * n, "baseline_rate": round(baseline, 4), "mde_relative": mde, "alpha": ALPHA, "power": POWER, "estimated_days": est_days}, window


async def _rate(mcp: MCPClient, entry: str, event: str, days: int = 28) -> tuple[float | None, int | None]:
    try:
        f = await mcp.call("product_analytics", "get_funnel", {"steps": [entry, event], "days": days})
    except ToolCallError:
        return None, None
    if "error" in f or not f.get("entered"):
        return None, None
    return f["steps"][1]["conversion_from_start"], f["entered"]


def build_issue_payload(exp: Experiment, opp: Opportunity, topic: str, evidence: list[Evidence], metrics: list[ExperimentMetric]) -> dict:
    primary = next((m for m in metrics if m.kind == "primary"), None)
    lines = [f"## Problem\n{exp.problem_hypothesis}", f"## Opportunity\n{opp.title} (ProductOS opportunity `{opp.id}`, score {opp.score}, evidence {opp.evidence_quality})",
             "## Supporting evidence"] + [f"- {e.source_type} {e.source_record_id}: \"{e.excerpt[:140]}\"" + (f" ({e.source_uri})" if e.source_uri else "") for e in evidence[:10]]
    lines += [f"## Proposed experiment: {exp.title}", f"- Hypothesis: {exp.hypothesis}", f"- Control: {exp.control}", f"- Variant: {exp.variant}", f"- Target population: {exp.target_population}",
              f"- Measurement window: {exp.measurement_window_days} days"]
    if exp.sample_size:
        lines.append(f"- Sample: {exp.sample_size['per_variant']} per variant (alpha {exp.sample_size['alpha']}, power {exp.sample_size['power']}, MDE {exp.sample_size['mde_relative']:.0%} relative)")
    if primary:
        lines.append(f"- Primary metric: {primary.metric_name} (baseline {primary.baseline}%, target {primary.target}%)")
    lines += [f"- Guardrail: {m.metric_name} ({m.direction}, max degradation {int(m.query_spec.get('max_degradation', 0) * 100)}%)" for m in metrics if m.kind == "guardrail"]
    return {"project": f"{label(topic)} improvements", "title": exp.title, "description": "\n".join(lines), "labels": ["experiment", "productos", topic],
            "metadata": {"opportunity_id": str(opp.id), "experiment_id": str(exp.id), "evidence_ids": [str(e.id) for e in evidence[:25]]}}


# --------------------------------------------------------------------------- nodes
async def draft_node(state: ExpState, config) -> dict:
    org_id, exp_id = uuid.UUID(state["org_id"]), uuid.UUID(state["experiment_id"])
    async with tenant_session(org_id) as s:
        exp = await s.get(Experiment, exp_id)
        if exp.status != "drafting":
            return {}  # resume-safe
        opp = await s.get(Opportunity, exp.opportunity_id)
        ws_id, topic = opp.workspace_id, opp.topic or ""
        opp_title, facts = opp.title, opp.observed_facts
    tpl = (TOPICS.get(topic) or {}).get("experiment")
    generic = tpl is None
    if generic:
        tpl = {"title": f"Address {label(topic).lower()} friction", "problem_hypothesis": opp_title, "solution": "Define a targeted change addressing the most-cited theme.",
               "hypothesis": f"Addressing the top-reported theme will improve outcomes for affected customers in {label(topic).lower()}.", "control": "Current experience.", "variant": "Targeted improvement (to be specified).",
               "target": "Affected customers.", "primary": {"name": f"{label(topic)} success rate", "numerator": None, "denominator": None, "description": "Needs an instrumented success event"}, "guardrails": [],
               "risks": ["No instrumented success metric exists for this topic yet"]}

    mcp = MCPClient(org_id=org_id, workspace_id=ws_id, actor="agent:opportunity_experiment", agent="opportunity_experiment", investigation_id=None)
    primary_cfg = tpl["primary"]
    baseline, entered = (None, None)
    if primary_cfg.get("numerator") and primary_cfg.get("denominator"):
        baseline, entered = await _rate(mcp, primary_cfg["denominator"], primary_cfg["numerator"])
    guards = []
    for g in tpl["guardrails"]:
        base, _ = (await _rate(mcp, g["denominator"], g["event"])) if g.get("denominator") else (None, None)
        guards.append((g, base))

    text = {k: tpl[k] if k in tpl else None for k in ("title", "problem_hypothesis", "hypothesis", "control", "variant")}
    text["proposed_solution"] = tpl["solution"]
    text["risks"] = list(tpl["risks"])
    llm = get_gateway()
    if not llm.offline:
        try:
            obj, _ = await llm.structured(ExperimentText, system="Polish the experiment text for a product manager. Keep it testable. Do not add numbers.",
                                          user=f"Opportunity: {opp_title}\nFacts: {[f['statement'] for f in facts][:4]}\nDraft: {text}", tier="primary", budget=BudgetTracker(), max_tokens=900)
            if prose_is_safe(obj.model_dump()):
                text.update(obj.model_dump())
        except LLMUnavailable:
            pass
    sample, window = design_numbers(baseline, entered)
    mde = DEFAULT_MDE
    criteria = {"alpha": ALPHA, "power": POWER, "min_relative_lift": mde, "min_sample_per_variant": sample["per_variant"] if sample else None,
                "guardrails": [{"metric": g["name"], "direction": g["direction"], "max_relative_degradation": g["max_degradation"]} for g, _ in guards]}
    plan = {"exposure_event": "experiment_exposed", "variant_property": "variant", "primary": {"numerator": primary_cfg.get("numerator"), "denominator": primary_cfg.get("denominator")},
            "guardrails": [{"name": g["name"], "event": g["event"], "denominator": g.get("denominator")} for g, _ in guards],
            "analysis": "Two-proportion z-test, fixed horizon, alpha 0.05 (two-sided), power 0.80; no interim peeking; check sample-ratio mismatch; report by segment.",
            "stratify_by": ["segment"], "baseline_window_days": 28}
    async with tenant_session(org_id) as s:
        exp = await s.get(Experiment, exp_id)
        exp.title, exp.problem_hypothesis, exp.proposed_solution, exp.hypothesis = text["title"], text["problem_hypothesis"], text["proposed_solution"], text["hypothesis"]
        exp.control, exp.variant, exp.target_population = text["control"], text["variant"], tpl["target"]
        exp.measurement_window_days, exp.sample_size, exp.risks, exp.measurement_plan, exp.success_criteria = window, sample, text["risks"], plan, criteria
        await s.execute(delete(ExperimentMetric).where(ExperimentMetric.experiment_id == exp_id))
        pm = ExperimentMetric(organization_id=org_id, experiment_id=exp_id, metric_name=primary_cfg["name"], kind="primary", direction="increase",
                              baseline=round(baseline * 100, 2) if baseline is not None else None, target=round(baseline * (1 + mde) * 100, 2) if baseline is not None else None, unit="%",
                              description=primary_cfg["description"], query_spec={"numerator": primary_cfg.get("numerator"), "denominator": primary_cfg.get("denominator")})
        s.add(pm)
        gms = []
        for g, base in guards:
            m = ExperimentMetric(organization_id=org_id, experiment_id=exp_id, metric_name=g["name"], kind="guardrail", direction=g["direction"],
                                 baseline=round(base * 100, 2) if base is not None else None, target=None, unit="%" if g.get("denominator") else "count", description=g["description"],
                                 query_spec={"event": g["event"], "denominator": g.get("denominator"), "max_degradation": g["max_degradation"]})
            s.add(m)
            gms.append({"baseline": base})
        exp.validation = validate_plan({"hypothesis": exp.hypothesis, "control": exp.control, "variant": exp.variant, "target_population": exp.target_population,
                                        "measurement_window_days": window}, {"baseline": pm.baseline}, [{}] * len(guards) if guards else [], sample, criteria)
        exp.status = "awaiting_review"
        await audit(s, org_id, "experiment.drafted", actor_type="agent", actor_id="agent:opportunity_experiment", target_type="experiment", target_id=exp_id, workspace_id=ws_id,
                    details={"validation": exp.validation, "sample_size": sample})
    return {}


async def review_node(state: ExpState, config) -> dict:
    decision = interrupt({"experiment_id": state["experiment_id"], "awaiting": "pm_review"})  # graph pauses here until resumed
    return {"review": decision}


async def finish_node(state: ExpState, config) -> dict:
    r = state["review"]
    await apply_review(uuid.UUID(state["org_id"]), uuid.UUID(state["experiment_id"]), uuid.UUID(r["user_id"]), r["decision"], r.get("note"))
    return {}


def _graph():
    g = StateGraph(ExpState)
    g.add_node("draft", draft_node)
    g.add_node("review", review_node)
    g.add_node("finish", finish_node)
    g.add_edge(START, "draft")
    g.add_edge("draft", "review")
    g.add_edge("review", "finish")
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer.get())


_compiled = None


def get_graph():
    global _compiled
    if _compiled is None:
        _compiled = _graph()
    return _compiled


def reset_graph() -> None:
    global _compiled
    _compiled = None


# --------------------------------------------------------------------------- entrypoints
async def run_experiment_draft(org_id: uuid.UUID, experiment_id: uuid.UUID) -> None:
    await checkpointer.init()
    async with tenant_session(org_id) as s:
        exp = await s.get(Experiment, experiment_id)
        thread = exp.thread_id
    cfg = {"configurable": {"thread_id": thread}}
    try:
        await get_graph().ainvoke({"org_id": str(org_id), "experiment_id": str(experiment_id)} if not (await get_graph().aget_state(cfg)).next else None, cfg)
    except Exception as e:  # noqa: BLE001
        log.exception("experiment draft failed")
        async with tenant_session(org_id) as s:
            exp = await s.get(Experiment, experiment_id)
            exp.status, exp.error = "failed", f"{type(e).__name__}: {str(e)[:300]}"
        raise


async def submit_review(org_id: uuid.UUID, experiment_id: uuid.UUID, user_id: uuid.UUID, decision: str, note: str | None) -> None:
    """Resume the paused graph; if its checkpoint is gone (e.g. in-memory saver after restart), apply the review directly."""
    await checkpointer.init()
    async with tenant_session(org_id) as s:
        thread = (await s.get(Experiment, experiment_id)).thread_id
    cfg = {"configurable": {"thread_id": thread}}
    snap = await get_graph().aget_state(cfg)
    if snap and snap.next:
        await get_graph().ainvoke(Command(resume={"decision": decision, "note": note, "user_id": str(user_id)}), cfg)
    else:
        await apply_review(org_id, experiment_id, user_id, decision, note)


async def apply_review(org_id: uuid.UUID, experiment_id: uuid.UUID, user_id: uuid.UUID, decision: str, note: str | None) -> None:
    async with tenant_session(org_id) as s:
        exp = (await s.execute(select(Experiment).where(Experiment.id == experiment_id).with_for_update())).scalar_one()
        if exp.status != "awaiting_review":
            return  # idempotent: already reviewed
        opp = await s.get(Opportunity, exp.opportunity_id)
        if decision == "reject":
            exp.status = "rejected"
            await audit(s, org_id, "experiment.rejected", actor_type="user", actor_id=user_id, target_type="experiment", target_id=exp.id, workspace_id=exp.workspace_id, details={"note": note})
            return
        exp.status = "approved"
        opp.status = "in_experiment"
        metrics = list((await s.execute(select(ExperimentMetric).where(ExperimentMetric.experiment_id == exp.id))).scalars())
        evs = list((await s.execute(select(Evidence).join(OpportunityEvidence, OpportunityEvidence.evidence_id == Evidence.id).where(OpportunityEvidence.opportunity_id == opp.id)
                                    .order_by(Evidence.source_timestamp.desc()).limit(10))).scalars())
        payload = build_issue_payload(exp, opp, opp.topic or "", evs, metrics)
        ap = await approvals.request_approval(s, org_id, exp.workspace_id, "create_issue", payload, requested_by=f"user:{user_id}", experiment_id=exp.id)
        await audit(s, org_id, "experiment.approved", actor_type="user", actor_id=user_id, target_type="experiment", target_id=exp.id, workspace_id=exp.workspace_id,
                    details={"note": note, "approval_id": str(ap.id)})
