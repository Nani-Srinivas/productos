"""Typed contracts. Every agent returns an `AgentEnvelope`; the orchestrator validates it before accepting it."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

AgentName = Literal["customer_voice", "analytics", "technical_context", "market_intelligence", "opportunity_experiment"]
EnvStatus = Literal["completed", "partial", "failed", "skipped"]


class AgentFinding(BaseModel):
    kind: str
    title: str
    summary: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ExecutionMetadata(BaseModel):
    model: str = "deterministic"
    duration_ms: int = 0
    tool_calls: int = 0
    tokens: int = 0
    degraded: bool = False


class AgentEnvelope(BaseModel):
    task_id: str
    agent: str
    status: EnvStatus
    summary: str = ""
    findings: list[AgentFinding] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    execution_metadata: ExecutionMetadata = Field(default_factory=ExecutionMetadata)

    @field_validator("evidence_ids")
    @classmethod
    def _uniq(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))


class PlanTask(BaseModel):
    task_id: str
    agent: AgentName
    objective: str
    depends_on: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)


class InvestigationPlan(BaseModel):
    mode: Literal["standard", "claim_check"] = "standard"
    question: str
    topics: list[str] = Field(default_factory=list)
    search_query: str = ""
    claim: dict[str, Any] | None = None
    tasks: list[PlanTask]
    notes: list[str] = Field(default_factory=list)


# ---- structured LLM outputs (prose only; numbers are computed in code)
class PlanHints(BaseModel):
    topics: list[str] = Field(default_factory=list, description="topic keys relevant to the question")
    intent: Literal["discover", "claim_check"] = "discover"


class ThemeSummary(BaseModel):
    summary: str = Field(max_length=700)


class OpportunityNarrative(BaseModel):
    title: str = Field(max_length=140)
    problem_statement: str = Field(max_length=700)
    hypotheses: list[str] = Field(default_factory=list, max_length=4)
    suggested_strategic_alignment: float | None = Field(default=None, ge=0, le=100)
    suggested_feasibility: float | None = Field(default=None, ge=0, le=100)


class ExperimentText(BaseModel):
    title: str = Field(max_length=140)
    problem_hypothesis: str = Field(max_length=600)
    proposed_solution: str = Field(max_length=600)
    hypothesis: str = Field(max_length=600)
    control: str = Field(max_length=300)
    variant: str = Field(max_length=300)
    risks: list[str] = Field(default_factory=list, max_length=6)
