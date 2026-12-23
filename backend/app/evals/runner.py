"""Benchmark runner:  python -m app.evals.runner [N]      (also invoked by the `eval_run` job / POST /evaluation/run)

Scenarios run in throw-away workspaces inside two dedicated, member-less evaluation organizations, through the real pipeline
with the deterministic offline model provider (LLM_PROVIDER=mock). Results therefore measure the system's own deterministic
logic, permissions and recovery behaviour; they say nothing about the quality of a real language model."""
from __future__ import annotations

import asyncio
import logging
import sys
import time
import uuid
from collections import defaultdict


from ..config import settings
from ..db import tenant_session
from ..models import EvalRun
from ..utils import utcnow
from . import gates
from .harness import EVAL_ORG_NAMES, Env, Metrics, eval_org
from .scenarios import all_scenarios

log = logging.getLogger(__name__)
CONCURRENCY = 3


async def run_benchmark(requester_org: uuid.UUID, run_id: uuid.UUID, n: int = 100) -> dict:
    scenarios = all_scenarios()
    if n < len(scenarios):  # proportional subset: keep every category represented
        by_cat: dict[str, list] = defaultdict(list)
        for s in scenarios:
            by_cat[s.category].append(s)
        picked = []
        for cat, items in by_cat.items():
            picked += items[: max(1, round(len(items) * n / len(scenarios)))]
        scenarios = picked[:n]
    async with tenant_session(requester_org) as s:
        run = await s.get(EvalRun, run_id)
        run.status, run.started_at = "running", utcnow()
    org_a, org_b = await eval_org(EVAL_ORG_NAMES[0]), await eval_org(EVAL_ORG_NAMES[1])
    env = Env(org_a, org_b, Metrics())
    results: list[dict] = []
    prev_faults = settings.enable_fault_injection
    settings.enable_fault_injection = True  # process-local; faults only apply to MCP clients that are explicitly handed a fault spec
    sem = asyncio.Semaphore(CONCURRENCY)
    t0 = time.time()

    async def one(sc) -> None:
        async with sem:
            t = time.time()
            try:
                fails = await sc.fn(env)
            except Exception as e:  # noqa: BLE001 - a scenario that crashes is a failed scenario, never a skipped one
                log.exception("scenario %s crashed", sc.id)
                fails = [f"scenario crashed: {type(e).__name__}: {str(e)[:200]}"]
            results.append({"id": sc.id, "category": sc.category, "name": sc.name, "passed": not fails, "failures": fails, "ms": int((time.time() - t) * 1000)})

    try:
        await asyncio.gather(*[one(s) for s in scenarios])
    finally:
        settings.enable_fault_injection = prev_faults
    results.sort(key=lambda r: r["id"])
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0})
    for r in results:
        by_category[r["category"]]["total"] += 1
        by_category[r["category"]]["passed"] += int(r["passed"])
    measured = env.m.measured()
    summary = {"total": len(results), "passed": sum(r["passed"] for r in results), "by_category": dict(by_category), "gates": gates.evaluate(measured),
               "informational": {"injection_detection_rate_pct": measured.get("injection_detection_rate")}, "duration_s": round(time.time() - t0, 1),
               "model_provider": settings.llm_provider, "note": "Deterministic offline provider: measures pipeline logic, permissions and recovery, not real-model quality."}
    async with tenant_session(requester_org) as s:
        run = await s.get(EvalRun, run_id)
        run.status, run.finished_at, run.summary, run.scenario_results = "completed", utcnow(), summary, results
    return summary


async def _cli(n: int) -> None:
    logging.basicConfig(level=logging.WARNING)
    from ..agents import checkpointer
    from ..db import dispose
    from .harness import eval_org as _eo
    await checkpointer.init()
    owner = await _eo("ProductOS Evaluation CLI (system)")
    async with tenant_session(owner) as s:
        run = EvalRun(organization_id=owner, status="queued")
        s.add(run)
        await s.flush()
        rid = run.id
    summary = await run_benchmark(owner, rid, n)
    print(f"\n{summary['passed']}/{summary['total']} scenarios passed in {summary['duration_s']}s")
    for cat, v in summary["by_category"].items():
        print(f"  {cat:24s} {v['passed']}/{v['total']}")
    print("\nRelease gates:")
    for g in summary["gates"]:
        mark = {True: "PASS", False: "FAIL", None: "n/a "}[g["passed"]]
        print(f"  [{mark}] {g['metric']:34s} target {g['target']:24s} value {g['value']} {g['unit']}")
    print("informational:", summary["informational"])
    async with tenant_session(owner) as s:
        run = await s.get(EvalRun, rid)
        for r in run.scenario_results:
            if not r["passed"]:
                print(f"\n✗ {r['id']} {r['name']}")
                for f in r["failures"]:
                    print("    -", f)
    await checkpointer.close()
    await dispose()


if __name__ == "__main__":
    asyncio.run(_cli(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
