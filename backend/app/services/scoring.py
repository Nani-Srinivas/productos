"""Trusted scoring code. Agents may *suggest* inputs; the final score is always computed here.

Weighted model:  Score = sum_i w_i * s_i   with s_i in [0,100], sum(w_i) = 1
RICE:            RICE  = Reach * Impact * Confidence / Effort
Evidence confidence is a data-quality measure and is NOT the probability that the idea succeeds."""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..utils import clamp

FACTORS = [
    "customer_impact",
    "business_impact",
    "strategic_alignment",
    "evidence_confidence",
    "reach",
    "implementation_feasibility",
]
DEFAULT_WEIGHTS = {
    "customer_impact": 0.25,
    "business_impact": 0.25,
    "strategic_alignment": 0.20,
    "evidence_confidence": 0.15,
    "reach": 0.10,
    "implementation_feasibility": 0.05,
}
FACTOR_LABELS = {
    "customer_impact": "Customer impact",
    "business_impact": "Business impact",
    "strategic_alignment": "Strategic alignment",
    "evidence_confidence": "Evidence confidence",
    "reach": "Reach",
    "implementation_feasibility": "Implementation feasibility",
}


class ScoringError(ValueError):
    pass


def validate_weights(weights: dict[str, float]) -> dict[str, float]:
    missing = [f for f in FACTORS if f not in weights]
    if missing:
        raise ScoringError(f"missing weights: {missing}")
    if any(weights[f] < 0 for f in FACTORS):
        raise ScoringError("weights must be non-negative")
    total = sum(weights[f] for f in FACTORS)
    if abs(total - 1.0) > 1e-6:
        raise ScoringError(f"weights must sum to 1.0 (got {total:.4f})")
    return {f: float(weights[f]) for f in FACTORS}


def weighted_score(inputs: dict[str, dict], weights: dict[str, float]) -> tuple[float, list[dict]]:
    """inputs: {factor: {value: 0-100, source: str, explanation: str}} -> (score, breakdown)"""
    w = validate_weights(weights)
    breakdown, total = [], 0.0
    for f in FACTORS:
        item = inputs.get(f, {"value": 0, "source": "computed", "explanation": "no data"})
        s = clamp(float(item.get("value", 0)), 0, 100)
        total += w[f] * s
        breakdown.append(
            {
                "factor": f,
                "weight": w[f],
                "score": round(s, 1),
                "weighted": round(w[f] * s, 2),
                "source": item.get("source", "computed"),
                "explanation": item.get("explanation", ""),
            }
        )
    return round(total, 2), breakdown


IMPACT_LEVELS = {0.25: "minimal", 0.5: "low", 1.0: "medium", 2.0: "high", 3.0: "massive"}


def rice_score(reach_users: float, impact: float, confidence: float, effort_person_months: float) -> float:
    if effort_person_months <= 0:
        raise ScoringError("effort must be > 0")
    return round(reach_users * impact * clamp(confidence) / effort_person_months, 2)


def rice_from_inputs(inputs: dict[str, dict], reach_users: float) -> tuple[float, list[dict]]:
    """Map the 0-100 factor values onto RICE terms so both methods share one input set (documented in docs/SCORING.md)."""
    g = lambda f: float(inputs.get(f, {}).get("value", 0))  # noqa: E731
    impact_val = (g("customer_impact") + g("business_impact")) / 2
    impact = 0.25 if impact_val < 20 else 0.5 if impact_val < 40 else 1.0 if impact_val < 60 else 2.0 if impact_val < 80 else 3.0
    confidence = clamp(g("evidence_confidence") / 100)
    effort = max(0.5, round(1 + (100 - g("implementation_feasibility")) / 100 * 5, 1))
    score = rice_score(reach_users, impact, confidence, effort)
    breakdown = [
        {"factor": "reach", "weight": 1, "score": reach_users, "weighted": reach_users, "source": "computed", "explanation": "unique customers affected (per quarter proxy)"},
        {"factor": "impact", "weight": 1, "score": impact, "weighted": impact, "source": "computed", "explanation": f"{IMPACT_LEVELS[impact]} (mean of customer & business impact = {impact_val:.0f})"},
        {"factor": "confidence", "weight": 1, "score": round(confidence, 2), "weighted": round(confidence, 2), "source": "computed", "explanation": "evidence confidence"},
        {"factor": "effort", "weight": 1, "score": effort, "weighted": effort, "source": "computed", "explanation": "person-months, from feasibility"},
    ]
    return score, breakdown


# --------------------------------------------------------------------------- evidence confidence
@dataclass
class EvidenceStats:
    total_records: int
    unique_customers: int
    source_types: int
    has_quantitative: bool
    recent_share: float  # share of evidence newer than 90 days
    contradiction_count: int
    injection_flagged: int = 0
    unknown_customer_share: float = 0.0


def evidence_confidence(s: EvidenceStats) -> tuple[float, dict[str, float]]:
    """Deterministic 0..1 data-quality score.

    volume (log-scaled unique customers)      0.30
    independence (unique customers / records) 0.20
    source diversity (qual + support + data)  0.20
    quantitative corroboration                0.20
    recency                                   0.10
    minus penalties: contradictions, flagged/unknown identity."""
    volume = clamp(math.log1p(s.unique_customers) / math.log1p(25))
    independence = clamp(s.unique_customers / s.total_records) if s.total_records else 0.0
    diversity = clamp((s.source_types - 1) / 2)
    quant = 1.0 if s.has_quantitative else 0.0
    parts = {
        "volume": 0.30 * volume,
        "independence": 0.20 * independence,
        "source_diversity": 0.20 * diversity,
        "quantitative": 0.20 * quant,
        "recency": 0.10 * clamp(s.recent_share),
    }
    penalty = min(0.25, 0.08 * s.contradiction_count) + min(0.15, 0.05 * s.injection_flagged) + 0.10 * s.unknown_customer_share
    parts["penalty"] = -penalty
    return round(clamp(sum(parts.values())), 3), {k: round(v, 3) for k, v in parts.items()}


def quality_label(conf: float) -> str:
    return "high" if conf >= 0.7 else "medium" if conf >= 0.45 else "low"


def explain_ranking(a: dict, b: dict) -> str:
    """Why `a` ranks above `b` – the factors that contributed most to the gap."""
    ba = {x["factor"]: x["weighted"] for x in a["score_breakdown"]}
    bb = {x["factor"]: x["weighted"] for x in b["score_breakdown"]}
    diffs = sorted(((f, ba.get(f, 0) - bb.get(f, 0)) for f in ba), key=lambda x: -abs(x[1]))[:3]
    parts = [f"{FACTOR_LABELS.get(f, f)} ({d:+.1f})" for f, d in diffs if abs(d) >= 0.1]
    return f"'{a['title']}' ({a['score']}) vs '{b['title']}' ({b['score']}): " + (", ".join(parts) or "scores are effectively tied")
