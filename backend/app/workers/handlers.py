"""Job handlers. Importing this module registers them with the queue."""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import update

from ..db import tenant_session
from ..models import EvalRun, Experiment, Investigation
from ..utils import utcnow
from .queue import handler

log = logging.getLogger(__name__)


async def _inv_dead(org_id: uuid.UUID, p: dict) -> None:
    async with tenant_session(org_id) as s:
        await s.execute(update(Investigation).where(Investigation.id == uuid.UUID(p["investigation_id"]), Investigation.status.in_(["queued", "running"]))
                        .values(status="failed", error=p.get("_error"), finished_at=utcnow()))


async def _exp_dead(org_id: uuid.UUID, p: dict) -> None:
    async with tenant_session(org_id) as s:
        await s.execute(update(Experiment).where(Experiment.id == uuid.UUID(p["experiment_id"]), Experiment.status == "drafting").values(status="failed", error=p.get("_error")))


async def _eval_dead(org_id: uuid.UUID, p: dict) -> None:
    async with tenant_session(org_id) as s:
        await s.execute(update(EvalRun).where(EvalRun.id == uuid.UUID(p["run_id"]), EvalRun.status.in_(["queued", "running"])).values(status="failed", finished_at=utcnow(), summary={"error": p.get("_error")}))


@handler("run_investigation", on_dead=_inv_dead)
async def run_investigation(org_id: uuid.UUID, p: dict) -> None:
    from ..agents.orchestrator import run_investigation as run
    await run(org_id, uuid.UUID(p["investigation_id"]), p.get("faults"))


@handler("draft_experiment", on_dead=_exp_dead)
async def draft_experiment(org_id: uuid.UUID, p: dict) -> None:
    from ..agents.experiment import run_experiment_draft
    await run_experiment_draft(org_id, uuid.UUID(p["experiment_id"]))


@handler("sync_integration")
async def sync_integration(org_id: uuid.UUID, p: dict) -> None:
    from ..services.sync import run_sync
    await run_sync(org_id, p)


@handler("eval_run", on_dead=_eval_dead)
async def eval_run(org_id: uuid.UUID, p: dict) -> None:
    from ..evals.runner import run_benchmark
    await run_benchmark(org_id, uuid.UUID(p["run_id"]), int(p.get("scenarios") or 100))
