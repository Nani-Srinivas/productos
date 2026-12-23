"""Recompute opportunity scores after a human edits score inputs or the workspace scoring config.
Always uses the trusted scoring code; the model is never involved."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Opportunity
from . import scoring
from .workspace_settings import merged


def rescore(opp: Opportunity, ws_settings: dict) -> None:
    cfg = merged(ws_settings)["scoring"]
    inputs = dict(opp.score_inputs or {})
    reach_users = float((opp.scope or {}).get("unique_customers") or 0)
    if cfg["method"] == "rice":
        opp.score, opp.score_breakdown = scoring.rice_from_inputs(inputs, reach_users)
    else:
        opp.score, opp.score_breakdown = scoring.weighted_score(inputs, cfg["weights"])
    opp.scoring_method = cfg["method"]


def apply_inputs(opp: Opportunity, updates: dict[str, float], note: str | None, reviewer: str) -> None:
    """Manual overrides replace a factor's value and are labelled `manual`. evidence_confidence is computed server-side and ignored."""
    inputs = dict(opp.score_inputs or {})
    for f, v in updates.items():
        if f == "evidence_confidence" or f not in scoring.FACTORS:
            continue
        if not 0 <= float(v) <= 100:
            raise scoring.ScoringError(f"{f} must be between 0 and 100")
        inputs[f] = {"value": float(v), "source": "manual", "explanation": f"set by {reviewer}" + (f": {note}" if note else "")}
    opp.score_inputs = inputs


async def refresh_ranking(session: AsyncSession, ws_id: uuid.UUID) -> None:
    rows = list((await session.execute(select(Opportunity).where(Opportunity.workspace_id == ws_id, Opportunity.status.notin_(["merged", "rejected"])).order_by(Opportunity.score.desc()))).scalars())
    for i, o in enumerate(rows):
        if len(rows) == 1:
            o.rank_explanation = "Only open opportunity in this workspace."
        elif i == 0:
            o.rank_explanation = "Ranked #1. " + scoring.explain_ranking(_d(o), _d(rows[1]))
        else:
            o.rank_explanation = f"Ranked #{i + 1}. " + scoring.explain_ranking(_d(rows[0]), _d(o))


def _d(o: Opportunity) -> dict:
    return {"title": o.title, "score": o.score, "score_breakdown": o.score_breakdown}


async def rescore_workspace(session: AsyncSession, ws_id: uuid.UUID, ws_settings: dict) -> int:
    rows = list((await session.execute(select(Opportunity).where(Opportunity.workspace_id == ws_id, Opportunity.status.notin_(["merged", "rejected"])))).scalars())
    for o in rows:
        rescore(o, ws_settings)
    await session.flush()
    await refresh_ranking(session, ws_id)
    return len(rows)
