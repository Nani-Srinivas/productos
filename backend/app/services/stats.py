"""Experiment statistics. Pure functions, no model involvement: success is decided by the agreed method."""
from __future__ import annotations

import math
from statistics import NormalDist

_N = NormalDist()


def sample_size_two_proportions(baseline: float, mde_relative: float, alpha: float = 0.05, power: float = 0.8) -> int:
    """Per-variant n to detect a relative lift of `mde_relative` over `baseline` (two-sided z-test)."""
    p1 = min(max(baseline, 1e-6), 1 - 1e-6)
    p2 = min(max(p1 * (1 + mde_relative), 1e-6), 1 - 1e-6)
    if p1 == p2:
        raise ValueError("MDE too small")
    z_a, z_b = _N.inv_cdf(1 - alpha / 2), _N.inv_cdf(power)
    pbar = (p1 + p2) / 2
    num = (z_a * math.sqrt(2 * pbar * (1 - pbar)) + z_b * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2
    return int(math.ceil(num / (p2 - p1) ** 2))


def two_proportion_test(x1: int, n1: int, x2: int, n2: int, alpha: float = 0.05) -> dict:
    """control = (x1, n1), variant = (x2, n2). Returns lift, z, two-sided p and a (1-alpha) CI on the difference."""
    if n1 <= 0 or n2 <= 0:
        raise ValueError("sample sizes must be positive")
    p1, p2 = x1 / n1, x2 / n2
    pool = (x1 + x2) / (n1 + n2)
    se_pool = math.sqrt(pool * (1 - pool) * (1 / n1 + 1 / n2)) or 1e-12
    z = (p2 - p1) / se_pool
    p = 2 * (1 - _N.cdf(abs(z)))
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    zc = _N.inv_cdf(1 - alpha / 2)
    d = p2 - p1
    return {
        "control_rate": p1,
        "variant_rate": p2,
        "absolute_lift": d,
        "relative_lift": (d / p1) if p1 else None,
        "z": z,
        "p_value": p,
        "ci_low": d - zc * se,
        "ci_high": d + zc * se,
        "significant": p < alpha,
    }


def evaluate_experiment(results: dict, criteria: dict) -> dict:
    """Compare observed results with the success criteria fixed *before* the experiment ran.

    criteria = {alpha, min_relative_lift, min_sample_per_variant,
                guardrails: [{metric, direction, max_relative_degradation}]}
    results  = {variants: {control: {users, conversions}, variant: {...}}, guardrails: {metric: {control, variant}}}"""
    alpha = criteria.get("alpha", 0.05)
    c, v = results["variants"]["control"], results["variants"]["variant"]
    test = two_proportion_test(int(c["conversions"]), int(c["users"]), int(v["conversions"]), int(v["users"]), alpha)
    issues: list[str] = []
    min_n = criteria.get("min_sample_per_variant", 0)
    underpowered = min(c["users"], v["users"]) < min_n
    if underpowered:
        issues.append(f"sample below the planned {min_n} per variant")

    breaches = []
    for g in criteria.get("guardrails", []):
        obs = results.get("guardrails", {}).get(g["metric"])
        if not obs or not obs.get("control"):
            issues.append(f"guardrail '{g['metric']}' has no observed data")
            continue
        change = (obs["variant"] - obs["control"]) / obs["control"]
        worse = change > g["max_relative_degradation"] if g["direction"] == "decrease" else -change > g["max_relative_degradation"]
        if worse:
            breaches.append({"metric": g["metric"], "relative_change": round(change, 4), "allowed": g["max_relative_degradation"]})

    min_lift = criteria.get("min_relative_lift", 0.0)
    if breaches:
        verdict = "guardrail_breach"
    elif underpowered or not test["significant"]:
        verdict = "inconclusive" if (underpowered or test["ci_high"] > 0) else "failure"
    elif (test["relative_lift"] or 0) >= min_lift:
        verdict = "success"
    else:
        verdict = "inconclusive"
    if test["significant"] and (test["relative_lift"] or 0) < 0:
        verdict = "failure"
    return {"verdict": verdict, "test": test, "guardrail_breaches": breaches, "issues": issues, "criteria": criteria}
