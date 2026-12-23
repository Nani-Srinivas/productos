"""Run context and the agent execution wrapper: persistence, timeouts, schema validation, never-raise semantics.
A failed agent yields a `failed` envelope with a limitation. Nothing is ever fabricated to look complete."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..config import settings
from ..db import tenant_session
from ..llm.gateway import BudgetExceeded, BudgetTracker, LLMGateway, LLMMeta, get_gateway
from ..mcp_client import MCPClient
from ..models import AgentRun, AgentTask
from ..observability import span
from ..utils import utcnow
from .contracts import AgentEnvelope, PlanTask

log = logging.getLogger(__name__)


@dataclass
class RunContext:
    org_id: uuid.UUID
    ws_id: uuid.UUID
    investigation_id: uuid.UUID
    user_id: uuid.UUID | None
    ws_settings: dict
    mcp: MCPClient
    budget: BudgetTracker
    llm: LLMGateway = field(default_factory=get_gateway)
    faults: dict = field(default_factory=dict)
    started: float = field(default_factory=time.time)
    llm_calls: int = 0
    degraded: bool = False
    models: set[str] = field(default_factory=set)

    def note_llm(self, meta: LLMMeta) -> None:
        self.llm_calls += 1
        self.degraded = self.degraded or meta.degraded
        self.models.add(meta.model)


AgentFn = Callable[[RunContext, PlanTask, MCPClient], Awaitable[AgentEnvelope]]


async def _upsert_run(ctx: RunContext, task: PlanTask, **vals: Any) -> uuid.UUID:
    async with tenant_session(ctx.org_id) as s:
        stmt = (pg_insert(AgentRun).values(organization_id=ctx.org_id, investigation_id=ctx.investigation_id, task_key=task.task_id, agent_name=task.agent, **vals)
                .on_conflict_do_update(index_elements=["investigation_id", "task_key"], set_=vals).returning(AgentRun.id))
        return (await s.execute(stmt)).scalar_one()


async def execute_agent(ctx: RunContext, task: PlanTask, fn: AgentFn) -> AgentEnvelope:
    run_id = await _upsert_run(ctx, task, status="running", started_at=utcnow(), finished_at=None, summary=task.objective, limitations=[])
    mcp = ctx.mcp.for_agent(task.agent, run_id)
    t0 = time.time()
    env: AgentEnvelope
    try:
        with span("agent.run", agent=task.agent, task=task.task_id, investigation=str(ctx.investigation_id)):
            raw = await asyncio.wait_for(fn(ctx, task, mcp), settings.agent_timeout_seconds)
        env = AgentEnvelope.model_validate(raw.model_dump() if isinstance(raw, AgentEnvelope) else raw)  # contract validation
    except ValidationError as e:
        env = AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed", summary="Agent output failed schema validation",
                            limitations=[f"agent returned an invalid envelope: {e.errors()[0]['msg']}"])
    except asyncio.TimeoutError:
        env = AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed", summary="Agent timed out",
                            limitations=[f"{task.agent} exceeded its {int(settings.agent_timeout_seconds)}s deadline"])
    except BudgetExceeded as e:
        env = AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed", summary="Token budget exhausted", limitations=[str(e)])
    except Exception as e:  # noqa: BLE001
        log.exception("agent %s crashed", task.agent)
        env = AgentEnvelope(task_id=task.task_id, agent=task.agent, status="failed", summary=f"Agent failed: {type(e).__name__}",
                            limitations=[f"{task.agent} failed: {type(e).__name__}: {str(e)[:200]}"])
    env.task_id, env.agent = task.task_id, task.agent
    if mcp.quarantined:
        env.limitations.append(f"{mcp.quarantined} tool-output field(s) contained instruction-like text and were withheld")
    meta = env.execution_metadata
    meta.duration_ms, meta.tool_calls = int((time.time() - t0) * 1000), mcp.calls
    meta.model = ",".join(sorted(ctx.models)) or meta.model

    await _upsert_run(ctx, task, status=env.status, summary=env.summary[:1000], duration_ms=meta.duration_ms, tool_calls=meta.tool_calls,
                      confidence=env.confidence, limitations=env.limitations, model=meta.model, finished_at=utcnow())
    async with tenant_session(ctx.org_id) as s:
        s.add(AgentTask(organization_id=ctx.org_id, agent_run_id=run_id, input=task.model_dump(), output=env.model_dump()))
    return env
