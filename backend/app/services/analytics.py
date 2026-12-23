"""Deterministic product analytics over `analytics_events`. All numbers come from SQL, never from a model.
Event names and windows are validated up front so a typo yields an explicit error instead of a silent 0%."""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..utils import canonical_json, sha256_hex, utcnow


class AnalyticsError(ValueError):
    def __init__(self, msg: str, unknown: list[str] | None = None, known: list[str] | None = None) -> None:
        super().__init__(msg)
        self.unknown, self.known = unknown, known


async def known_events(session: AsyncSession, ws_id: uuid.UUID) -> dict[str, int]:
    rows = (await session.execute(text("select event, count(*) from analytics_events where workspace_id=:w group by event"), {"w": ws_id})).all()
    return {r[0]: r[1] for r in rows}


async def _validate(session, ws_id, events: list[str]) -> None:
    known = await known_events(session, ws_id)
    if not known:
        raise AnalyticsError("no analytics events available in this workspace")
    missing = [e for e in events if e not in known]
    if missing:
        raise AnalyticsError(f"unknown event(s) {missing}; known events: {sorted(known)}", unknown=missing, known=sorted(known))


def _days(days: int) -> int:
    if not 1 <= int(days) <= 365:
        raise AnalyticsError("days must be between 1 and 365")
    return int(days)


def _spec(name: str, **kw: Any) -> dict:
    spec = {"query": name, **kw}
    spec["query_hash"] = "sha256:" + sha256_hex(canonical_json(spec))[:16]
    return spec


async def get_funnel(session: AsyncSession, ws_id: uuid.UUID, steps: list[str], days: int = 90, segment: str | None = None, plan: str | None = None) -> dict:
    if len(steps) < 2 or len(steps) > 10:
        raise AnalyticsError("a funnel needs 2-10 steps")
    days = _days(days)
    await _validate(session, ws_id, steps)
    cols = ", ".join(f"min(ts) filter (where event = :s{i}) as t{i}" for i in range(len(steps)))
    counts = []
    for i in range(len(steps)):
        cond = " and ".join(["t0 is not null"] + [f"t{j} is not null and t{j} >= t{j - 1}" for j in range(1, i + 1)])
        counts.append(f"count(*) filter (where {cond}) as c{i}")
    sql = f"""
      with u as (
        select user_key, {cols} from analytics_events
        where workspace_id = :w and ts >= :since and event = any(:evs)
          and (cast(:seg as text) is null or segment = :seg) and (cast(:plan as text) is null or plan = :plan)
        group by user_key)
      select {", ".join(counts)} from u"""
    params: dict[str, Any] = {"w": ws_id, "since": utcnow() - timedelta(days=days), "evs": steps, "seg": segment, "plan": plan}
    params.update({f"s{i}": s for i, s in enumerate(steps)})
    row = (await session.execute(text(sql), params)).one()
    totals = [int(x or 0) for x in row]
    out, first = [], totals[0]
    for i, s in enumerate(steps):
        prev = totals[i - 1] if i else totals[0]
        out.append({
            "step": s, "users": totals[i],
            "conversion_from_start": round(totals[i] / first, 4) if first else None,
            "conversion_from_previous": round(totals[i] / prev, 4) if prev else None,
            "drop_off_from_previous": round(1 - totals[i] / prev, 4) if (i and prev) else 0.0,
        })
    worst = max((s for s in out[1:] if s["users"] is not None), key=lambda s: s["drop_off_from_previous"], default=None)
    return {"steps": out, "overall_conversion": round(totals[-1] / first, 4) if first else None, "entered": first,
            "largest_drop": {"from": steps[out.index(worst) - 1], "to": worst["step"], "drop_off": worst["drop_off_from_previous"], "users_lost": totals[out.index(worst) - 1] - worst["users"]} if worst else None,
            "window_days": days, "filters": {"segment": segment, "plan": plan},
            "query": _spec("funnel", steps=steps, days=days, segment=segment, plan=plan)}


async def compare_cohorts(session, ws_id, steps: list[str], by: str = "segment", days: int = 90) -> dict:
    if by not in {"segment", "plan"}:
        raise AnalyticsError("by must be 'segment' or 'plan'")
    vals = (await session.execute(text(f"select distinct {by} from analytics_events where workspace_id=:w and {by} is not null order by 1"), {"w": ws_id})).scalars().all()
    cohorts = []
    for v in vals:
        f = await get_funnel(session, ws_id, steps, days, **{by: v})
        if f["entered"]:
            cohorts.append({by: v, "entered": f["entered"], "overall_conversion": f["overall_conversion"],
                            "steps": [{"step": s["step"], "users": s["users"], "conversion_from_previous": s["conversion_from_previous"]} for s in f["steps"]]})
    return {"by": by, "cohorts": cohorts, "window_days": days, "query": _spec("compare_cohorts", steps=steps, by=by, days=days)}


async def get_retention(session, ws_id, days: int = 90, weeks: int = 4, anchor_event: str | None = None) -> dict:
    days = _days(days)
    weeks = max(1, min(int(weeks), 12))
    if anchor_event:
        await _validate(session, ws_id, [anchor_event])
    sql = """
      with first as (select user_key, min(ts) as f from analytics_events
                     where workspace_id=:w and ts >= :since and (cast(:anchor as text) is null or event=:anchor) group by user_key),
      act as (select e.user_key, floor(extract(epoch from (e.ts - f.f)) / 604800)::int as wk
              from analytics_events e join first f using (user_key) where e.workspace_id=:w and e.ts >= f.f)
      select wk, count(distinct user_key) from act where wk between 0 and :weeks group by wk order by wk"""
    rows = (await session.execute(text(sql), {"w": ws_id, "since": utcnow() - timedelta(days=days), "anchor": anchor_event, "weeks": weeks})).all()
    base = next((r[1] for r in rows if r[0] == 0), 0)
    by_wk = {r[0]: r[1] for r in rows}
    return {"cohort_size": base, "weeks": [{"week": w, "active_users": by_wk.get(w, 0), "retention": round(by_wk.get(w, 0) / base, 4) if base else None} for w in range(weeks + 1)],
            "note": "weeks after a user's first event in the window; later weeks of recent users are right-censored",
            "window_days": days, "query": _spec("retention", days=days, weeks=weeks, anchor_event=anchor_event)}


async def get_feature_usage(session, ws_id, events: list[str], days: int = 30, segment: str | None = None) -> dict:
    days = _days(days)
    await _validate(session, ws_id, events)
    rows = (await session.execute(text("""
        select event, coalesce(segment,'unknown') seg, count(*) n, count(distinct user_key) u from analytics_events
        where workspace_id=:w and ts >= :since and event = any(:evs) and (cast(:seg as text) is null or segment=:seg)
        group by event, seg order by event, seg"""), {"w": ws_id, "since": utcnow() - timedelta(days=days), "evs": events, "seg": segment})).all()
    total_users = (await session.execute(text("select count(distinct user_key) from analytics_events where workspace_id=:w and ts >= :since and (cast(:seg as text) is null or segment=:seg)"),
                                         {"w": ws_id, "since": utcnow() - timedelta(days=days), "seg": segment})).scalar_one()
    per: dict[str, dict] = {}
    for ev, seg, n, u in rows:
        d = per.setdefault(ev, {"event": ev, "events": 0, "unique_users": 0, "by_segment": {}})
        d["events"] += n
        d["unique_users"] += u
        d["by_segment"][seg] = {"events": n, "unique_users": u}
    for d in per.values():
        d["adoption_rate"] = round(d["unique_users"] / total_users, 4) if total_users else None
    return {"features": list(per.values()), "active_users_in_window": total_users, "window_days": days,
            "query": _spec("feature_usage", events=events, days=days, segment=segment)}


async def get_metric_trend(session, ws_id, event: str, days: int = 56, grain: str = "week") -> dict:
    days = _days(days)
    if grain not in {"day", "week"}:
        raise AnalyticsError("grain must be day or week")
    await _validate(session, ws_id, [event])
    rows = (await session.execute(text(f"""
        select date_trunc('{grain}', ts) p, count(*) n, count(distinct user_key) u from analytics_events
        where workspace_id=:w and event=:e and ts >= :since group by p order by p"""), {"w": ws_id, "e": event, "since": utcnow() - timedelta(days=days)})).all()
    pts = [{"period": r[0].date().isoformat(), "events": r[1], "unique_users": r[2]} for r in rows]
    change = None
    if len(pts) >= 3:  # exclude the (partial) latest period
        a, b = pts[-3]["unique_users"], pts[-2]["unique_users"]
        change = round((b - a) / a, 4) if a else None
    return {"event": event, "grain": grain, "points": pts, "latest_period_partial": True, "last_full_period_change": change,
            "window_days": days, "query": _spec("metric_trend", event=event, days=days, grain=grain)}


async def observed_conversion(session, ws_id, entry_event: str, goal_event: str, days: int = 90) -> dict:
    """Baseline conversion used for experiment sample-size planning."""
    f = await get_funnel(session, ws_id, [entry_event, goal_event], days)
    return {"entered": f["entered"], "converted": f["steps"][1]["users"], "rate": f["steps"][1]["conversion_from_start"], "query": f["query"]}


async def experiment_counts(session, ws_id, exposure_event: str, goal_event: str, variant_prop: str = "variant", since=None) -> dict | None:
    """If the product emits exposure events with properties->>variant, return per-variant users/conversions."""
    rows = (await session.execute(text("""
        with exp as (select user_key, properties->>:vp as v, min(ts) t from analytics_events
                     where workspace_id=:w and event=:x and properties ? :vp and (cast(:since as timestamptz) is null or ts >= :since) group by user_key, v)
        select v, count(*) users, count(*) filter (where exists (select 1 from analytics_events g where g.workspace_id=:w and g.user_key=exp.user_key and g.event=:g and g.ts >= exp.t)) conv
        from exp group by v"""), {"w": ws_id, "x": exposure_event, "g": goal_event, "vp": variant_prop, "since": since})).all()
    if not rows:
        return None
    return {r[0]: {"users": r[1], "conversions": r[2]} for r in rows}
