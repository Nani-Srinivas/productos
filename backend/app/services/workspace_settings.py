from __future__ import annotations

import copy
from typing import Any

from .scoring import DEFAULT_WEIGHTS, validate_weights

DEFAULTS: dict[str, Any] = {
    "scoring": {"method": "weighted", "weights": DEFAULT_WEIGHTS},
    "strategic_priorities": ["activation", "onboarding", "retention", "enterprise readiness"],
    "funnels": {
        "onboarding": ["signup", "workspace_created", "workspace_configured", "first_project_created", "teammate_invited"]
    },
    "topic_step_map": {"workspace_setup": "workspace_configured", "integrations": "workspace_configured", "dashboard": "dashboard_viewed"},
    "retention_days": 365,
}


def merged(raw: dict | None) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULTS)
    for k, v in (raw or {}).items():
        if k == "scoring" and isinstance(v, dict):
            out["scoring"]["method"] = v.get("method", out["scoring"]["method"])
            out["scoring"]["weights"] = {**out["scoring"]["weights"], **v.get("weights", {})}
        else:
            out[k] = v
    return out


def validate(settings_obj: dict[str, Any]) -> dict[str, Any]:
    s = merged(settings_obj)
    if s["scoring"]["method"] not in {"weighted", "rice"}:
        raise ValueError("scoring.method must be 'weighted' or 'rice'")
    s["scoring"]["weights"] = validate_weights(s["scoring"]["weights"])
    for name, steps in s["funnels"].items():
        if not isinstance(steps, list) or len(steps) < 2:
            raise ValueError(f"funnel '{name}' needs at least two steps")
    if int(s["retention_days"]) < 7:
        raise ValueError("retention_days must be >= 7")
    return s
