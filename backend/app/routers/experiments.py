from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..agents import experiment as exp_agent
from ..audit import audit
from ..deps import Principal, need, principal, workspace_id_q
from ..models import Experiment, ExperimentMetric, ExperimentResult
from ..services import analytics, stats
from .serializers import experiments_json

router = APIRouter(prefix="/experiments", tags=["experiments"])
EDITABLE = ("title", "problem_hypothesis", "proposed_solution", "hypothesis", "control", "variant", "target_population", "risks")


class ReviewIn(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=2000)
    acknowledge_issues: bool = False


class Arm(BaseModel):
    users: int = Field(gt=0)
    conversions: int = Field(ge=0)


class Variants(BaseModel):
    control: Arm
    variant: Arm


class ResultsIn(BaseModel):
    variants: Variants
    guardrails: dict[str, dict[str, float]] | None = None


async def _get(p: Principal, exp_id: uuid.UUID, lock: bool = False) -> Experiment:
    q = select(Experiment).where(Experiment.id == exp_id)
    e = (await p.session.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if e is None:
        raise HTTPException(404, "experiment not found")
    return e


async def _out(p: Principal, e: Experiment) -> dict:
    await p.session.flush()  # refresh() would otherwise discard pending edits
    await p.session.refresh(e)
    return (await experiments_json(p.session, [e]))[0]


@router.get("")
async def list_experiments(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function"), status: str | None = None) -> list[dict]:
    q = select(Experiment).where(Experiment.workspace_id == ws_id).order_by(Experiment.created_at.desc())
    if status:
        q = q.where(Experiment.status == status)
    return await experiments_json(p.session, list((await p.session.execute(q)).scalars()))


@router.get("/{experiment_id}")
async def get_experiment(experiment_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    return await _out(p, await _get(p, experiment_id))


@router.patch("/{experiment_id}")
async def patch_experiment(experiment_id: uuid.UUID, body: dict, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    db = p.session
    e = await _get(p, experiment_id, lock=True)
    if e.status != "awaiting_review":
        raise HTTPException(409, f"experiment is '{e.status}'; only drafts awaiting review can be edited")
    allowed = set(EDITABLE) | {"measurement_window_days", "primary_metric", "guardrail_metrics"}
    unknown = set(body) - allowed
    if unknown:
        raise HTTPException(422, f"fields not editable: {sorted(unknown)}")
    changed: list[str] = []
    for f in EDITABLE:
        if f in body:
            v = body[f]
            if f == "risks":
                if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                    raise HTTPException(422, "risks must be a list of strings")
            elif not isinstance(v, str):
                raise HTTPException(422, f"{f} must be a string")
            setattr(e, f, v)
            changed.append(f)
    if "measurement_window_days" in body:
        try:
            e.measurement_window_days = int(body["measurement_window_days"])
        except (TypeError, ValueError) as err:
            raise HTTPException(422, "measurement_window_days must be an integer") from err
        changed.append("measurement_window_days")
    metrics = list((await db.execute(select(ExperimentMetric).where(ExperimentMetric.experiment_id == e.id))).scalars())
    primary = next((m for m in metrics if m.kind == "primary"), None)
    old_baseline = primary.baseline if primary else None
    if "primary_metric" in body and primary:
        pm = body["primary_metric"] or {}
        for k in ("metric_name", "description", "unit"):
            if k in pm:
                setattr(primary, k, str(pm[k]))
        for k in ("baseline", "target"):
            if k in pm:
                setattr(primary, k, float(pm[k]) if pm[k] is not None else None)
        changed.append("primary_metric")
    if "guardrail_metrics" in body:
        keep = {str(g.get("id")) for g in body["guardrail_metrics"] if g.get("id")}
        for m in metrics:
            if m.kind == "guardrail" and str(m.id) not in keep:
                await db.delete(m)
        for g in body["guardrail_metrics"]:
            m = next((x for x in metrics if str(x.id) == str(g.get("id"))), None)
            if m is None:
                db.add(ExperimentMetric(organization_id=p.org_id, experiment_id=e.id, metric_name=str(g.get("metric_name", "Guardrail"))[:200], kind="guardrail", direction=g.get("direction", "decrease"),
                                        baseline=g.get("baseline"), unit=g.get("unit", "%"), description=g.get("description", ""), query_spec={"max_degradation": float(g.get("max_degradation", 0.1))}))
            else:
                for k in ("metric_name", "direction", "baseline", "description", "unit"):
                    if k in g:
                        setattr(m, k, g[k])
                if "max_degradation" in g:
                    m.query_spec = {**(m.query_spec or {}), "max_degradation": float(g["max_degradation"])}
        changed.append("guardrail_metrics")
    await db.flush()
    metrics = list((await db.execute(select(ExperimentMetric).where(ExperimentMetric.experiment_id == e.id))).scalars())
    primary = next((m for m in metrics if m.kind == "primary"), None)
    guards = [m for m in metrics if m.kind == "guardrail"]
    # keep the sample-size design consistent with an edited baseline
    sample, criteria = e.sample_size, dict(e.success_criteria or {})
    if primary and primary.baseline is not None and primary.baseline != old_baseline and 0 < primary.baseline < 100:
        per_day = (sample["total"] / sample["estimated_days"]) if sample and sample.get("estimated_days") else None
        n = stats.sample_size_two_proportions(primary.baseline / 100, criteria.get("min_relative_lift", exp_agent.DEFAULT_MDE), exp_agent.ALPHA, exp_agent.POWER)
        sample = {"per_variant": n, "total": 2 * n, "baseline_rate": round(primary.baseline / 100, 4), "mde_relative": criteria.get("min_relative_lift", exp_agent.DEFAULT_MDE),
                  "alpha": exp_agent.ALPHA, "power": exp_agent.POWER, "estimated_days": int(-(-2 * n // per_day)) if per_day else None}
        e.sample_size = sample
        criteria["min_sample_per_variant"] = n
        primary.target = round(primary.baseline * (1 + criteria.get("min_relative_lift", exp_agent.DEFAULT_MDE)), 2)
    criteria["guardrails"] = [{"metric": g.metric_name, "direction": g.direction, "max_relative_degradation": (g.query_spec or {}).get("max_degradation", 0.1)} for g in guards]
    e.success_criteria = criteria
    e.validation = exp_agent.validate_plan({k: getattr(e, k) for k in ("hypothesis", "control", "variant", "target_population", "measurement_window_days")}, {"baseline": primary.baseline if primary else None},
                                           [{}] * len(guards), sample, criteria)
    await audit(db, p.org_id, "experiment.edited", actor_type="user", actor_id=p.user_id, target_type="experiment", target_id=e.id, workspace_id=e.workspace_id, details={"fields": changed, "validation": e.validation})
    return await _out(p, e)


@router.post("/{experiment_id}/review")
async def review(experiment_id: uuid.UUID, body: ReviewIn, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    e = await _get(p, experiment_id)
    if e.status != "awaiting_review":
        raise HTTPException(409, f"experiment is '{e.status}', not awaiting review")
    if body.decision == "approve" and not (e.validation or {}).get("passed") and not body.acknowledge_issues:
        raise HTTPException(409, {"message": "plan has unresolved validation issues; fix them or resubmit with acknowledge_issues=true", "issues": (e.validation or {}).get("issues", [])})
    note = body.note
    if body.decision == "approve" and not (e.validation or {}).get("passed"):
        note = f"[approved with acknowledged issues: {'; '.join(e.validation.get('issues', []))}] {note or ''}".strip()
    await audit(p.session, p.org_id, "experiment.review_submitted", actor_type="user", actor_id=p.user_id, target_type="experiment", target_id=e.id, workspace_id=e.workspace_id,
                details={"decision": body.decision, "acknowledged_issues": body.acknowledge_issues})
    await p.session.commit()  # release locks/visibility before the graph opens its own sessions
    await exp_agent.submit_review(p.org_id, e.id, p.user_id, body.decision, note)
    return await _out(p, e)


async def _evaluate(p: Principal, e: Experiment, results: dict, source: str) -> dict:
    criteria = dict(e.success_criteria or {})
    criteria["min_sample_per_variant"] = criteria.get("min_sample_per_variant") or 0
    ev = stats.evaluate_experiment(results, criteria)
    p.session.add(ExperimentResult(organization_id=p.org_id, experiment_id=e.id, data={**results, "source": source}, verdict=ev["verdict"], evaluation=ev))
    underpowered = any("sample below" in i for i in ev["issues"])
    if not (ev["verdict"] == "inconclusive" and underpowered):
        e.status = "completed"
    await audit(p.session, p.org_id, "experiment.result_recorded", actor_type="user", actor_id=p.user_id, target_type="experiment", target_id=e.id, workspace_id=e.workspace_id,
                details={"verdict": ev["verdict"], "source": source})
    return await _out(p, e)


@router.post("/{experiment_id}/results")
async def post_results(experiment_id: uuid.UUID, body: ResultsIn, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    e = await _get(p, experiment_id, lock=True)
    if e.status not in {"running", "completed"}:
        raise HTTPException(409, f"results can only be recorded for a running experiment (status is '{e.status}')")
    for name, arm in (("control", body.variants.control), ("variant", body.variants.variant)):
        if arm.conversions > arm.users:
            raise HTTPException(422, f"{name}: conversions cannot exceed users")
    return await _evaluate(p, e, body.model_dump(exclude_none=True), "manual")


@router.post("/{experiment_id}/results/collect")
async def collect_results(experiment_id: uuid.UUID, p: Principal = Depends(need("pm"), scope="function")) -> dict:
    e = await _get(p, experiment_id, lock=True)
    if e.status not in {"running", "completed"}:
        raise HTTPException(409, f"experiment is '{e.status}', not running")
    plan = e.measurement_plan or {}
    goal = (plan.get("primary") or {}).get("numerator")
    if not goal:
        raise HTTPException(409, "this experiment has no instrumented primary metric to collect")
    counts = await analytics.experiment_counts(p.session, e.workspace_id, plan.get("exposure_event", "experiment_exposed"), goal, plan.get("variant_property", "variant"))
    if not counts or "control" not in counts or "variant" not in counts:
        raise HTTPException(409, "no exposure events with control/variant assignment found in analytics; record results manually instead")
    guardrails: dict[str, dict[str, float]] = {}
    for g in plan.get("guardrails", []):  # observed as the share of exposed users who fired the guardrail event
        gc = await analytics.experiment_counts(p.session, e.workspace_id, plan.get("exposure_event", "experiment_exposed"), g["event"], plan.get("variant_property", "variant"))
        if gc and "control" in gc and "variant" in gc and gc["control"]["users"] and gc["variant"]["users"]:
            guardrails[g["name"]] = {"control": gc["control"]["conversions"] / gc["control"]["users"], "variant": gc["variant"]["conversions"] / gc["variant"]["users"]}
    return await _evaluate(p, e, {"variants": {k: counts[k] for k in ("control", "variant")}, "guardrails": guardrails}, "analytics")
