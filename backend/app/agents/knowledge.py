"""Topic knowledge: labels, themes, funnel links and experiment templates. Keeping this as data (not prompt text)
makes behaviour testable and lets every number stay deterministic."""
from __future__ import annotations

import re

TOPICS: dict[str, dict] = {
    "workspace_setup": {
        "label": "Workspace setup", "title": "Users struggle to complete workspace configuration",
        "problem": "New users hit friction during workspace setup and configuration, which may keep them from reaching activation.",
        "hypothesis": "Workspace configuration may be a significant activation barrier. The cause (unclear instructions, integration problems or technical failures) is not yet established.",
        "needs": "Session replays or interviews with users who abandoned configuration, and error-rate data per wizard step",
        "step_event": "workspace_configured", "entry_event": "workspace_created", "goal_event": "workspace_configured",
        "priority_keywords": ["activation", "onboarding", "setup"],
        "themes": [("Unclear setup instructions", r"unclear|instructions|confus|did not know|do not know|which configuration"),
                   ("Integration configuration errors", r"integration|api key|data source|token"),
                   ("Wizard loses progress", r"progress|reset|start over|refresh|does not save"),
                   ("Too many configuration decisions", r"too many|overwhelm|decisions|required|too long|far too long"),
                   ("Errors and failures during setup", r"error|fail|stuck|cannot|could not|can't|spinner")],
        "experiment": {
            "title": "Simplify workspace configuration",
            "problem_hypothesis": "Users abandon onboarding because the workspace configuration process asks for too many decisions and fails without clear recovery.",
            "solution": "Introduce a simplified configuration flow with progressive disclosure, step autosave and inline validation of integration credentials.",
            "hypothesis": "Reducing the number of required configuration decisions and preserving progress will increase the share of new workspaces that complete configuration.",
            "control": "Existing configuration wizard.", "variant": "Simplified wizard: required fields first, optional steps deferred, autosave, inline validation.",
            "target": "New users who have created a workspace and not yet configured it.",
            "primary": {"name": "Workspace configuration completion rate", "numerator": "workspace_configured", "denominator": "workspace_created", "description": "Share of new workspaces that complete configuration"},
            "guardrails": [
                {"name": "Configuration error rate", "direction": "decrease", "event": "configuration_error", "denominator": "workspace_created", "max_degradation": 0.10, "description": "Share of new workspaces that hit a configuration error"},
                {"name": "Seven-day activation", "direction": "increase", "event": "activated_7d", "denominator": "workspace_configured", "max_degradation": 0.05, "description": "Share of configured workspaces activated within 7 days"},
            ],
            "risks": ["Simplified flow may defer settings that matter later, hurting configuration quality", "Segment mix differs (SMB drops more than enterprise); stratify analysis by segment",
                      "Novelty effects can inflate early results; keep the planned horizon"],
        },
    },
    "integrations": {
        "label": "Integrations", "title": "Integration setup is error-prone",
        "problem": "Customers report difficulty connecting and configuring integrations.",
        "hypothesis": "Integration credential validation and error messaging may be causing failed connections.", "needs": "Error logs per integration provider",
        "step_event": "workspace_configured", "entry_event": "workspace_created", "goal_event": "workspace_configured",
        "priority_keywords": ["integration", "activation"], "themes": [("Connection errors", r"error|fail|invalid|token"), ("Unclear configuration", r"unclear|confus|which")],
        "experiment": None,
    },
    "dashboard": {
        "label": "Dashboard", "title": "Dashboard layout does not meet some customers' reporting needs",
        "problem": "A group of customers asks for a redesigned, more customizable dashboard.",
        "hypothesis": "Customizable dashboards could improve satisfaction for heavy dashboard users, but demand may be concentrated in a small set of accounts.",
        "needs": "Usage data on customization attempts and interviews with requesting and non-requesting accounts",
        "step_event": "dashboard_viewed", "entry_event": "dashboard_viewed", "goal_event": "dashboard_customized",
        "priority_keywords": ["enterprise", "retention"],
        "themes": [("Cluttered layout", r"cluttered|layout|home screen"), ("No widget customization", r"widget|rearrang|customiz"),
                   ("Executive reporting needs", r"executive|leadership|board|reporting|charts at a glance"), ("Outdated look and feel", r"outdated|redesign")],
        "experiment": {
            "title": "Customizable dashboard widgets for enterprise accounts",
            "problem_hypothesis": "Enterprise users cannot arrange the dashboard for executive reporting, reducing perceived value.",
            "solution": "Release drag-and-drop widget layout (already prototyped behind a feature flag) to a subset of enterprise users.",
            "hypothesis": "Enabling widget customization will increase the share of dashboard viewers who customize their dashboard.",
            "control": "Existing fixed dashboard layout.", "variant": "Dashboard with drag-and-drop widget layout.",
            "target": "Active dashboard viewers in enterprise and mid-market accounts.",
            "primary": {"name": "Dashboard customization rate", "numerator": "dashboard_customized", "denominator": "dashboard_viewed", "description": "Share of dashboard viewers who customize their layout"},
            "guardrails": [{"name": "Dashboard views per user", "direction": "increase", "event": "dashboard_viewed", "denominator": None, "max_degradation": 0.05, "description": "Dashboard engagement must not drop"}],
            "risks": ["Demand concentrated in few accounts: results may not generalise", "Existing users who prefer the current layout may be disrupted; keep an opt-out"],
        },
    },
    "performance": {"label": "Performance", "title": "Reports and pages load slowly", "problem": "Customers report slow loading and timeouts.", "hypothesis": "Large datasets may exceed query time budgets.",
                    "needs": "Latency percentiles per report", "step_event": None, "priority_keywords": ["retention", "enterprise readiness"], "themes": [("Slow reports", r"report|loading|slow"), ("Timeouts", r"timeout")], "experiment": None},
    "reporting_export": {"label": "Reporting and export", "title": "Export and scheduled reporting gaps", "problem": "Customers hit limits when exporting or scheduling reports.", "hypothesis": "Export fidelity issues may block reporting workflows.",
                         "needs": "Export failure logs", "step_event": None, "priority_keywords": ["enterprise readiness"], "themes": [("Export problems", r"export|csv|drops"), ("Scheduled reports", r"schedul|digest")], "experiment": None},
    "notifications": {"label": "Notifications", "title": "Notification volume and controls", "problem": "Customers find notifications noisy or hard to configure.", "hypothesis": "A digest option may reduce noise.", "needs": "Notification opt-out data",
                      "step_event": None, "priority_keywords": [], "themes": [("Too many alerts", r"too many|alerts"), ("Hard to configure", r"hard to find|settings")], "experiment": None},
    "pricing_billing": {"label": "Pricing and billing", "title": "Billing clarity issues", "problem": "Customers find invoices or pricing unclear.", "hypothesis": "Invoice detail may reduce support load.", "needs": "Billing ticket volume trend",
                        "step_event": None, "priority_keywords": [], "themes": [("Invoice clarity", r"invoice|charged"), ("Pricing page", r"pricing|overage")], "experiment": None},
    "authentication": {"label": "Authentication", "title": "Login and SSO reliability", "problem": "Customers report login, SSO and password reset failures.", "hypothesis": "SSO redirect handling may fail for some tenants.", "needs": "Auth error logs",
                       "step_event": None, "priority_keywords": ["enterprise readiness"], "themes": [("SSO", r"sso|loops"), ("Password reset", r"password|reset"), ("2FA lockout", r"2fa|locked")], "experiment": None},
    "permissions": {"label": "Permissions", "title": "Permission model too coarse", "problem": "Customers need finer-grained roles.", "hypothesis": "Granular roles may unblock larger teams.", "needs": "Role usage data",
                    "step_event": None, "priority_keywords": ["enterprise readiness"], "themes": [("Granular roles", r"roles|granular|finer|coarse|contractor")], "experiment": None},
    "mobile": {"label": "Mobile", "title": "Mobile app stability and availability", "problem": "Customers report mobile crashes or ask for more platforms.", "hypothesis": "Crash fixes may matter more than new platforms.", "needs": "Crash analytics",
               "step_event": None, "priority_keywords": [], "themes": [("Crashes", r"crash"), ("Platform requests", r"android|ios")], "experiment": None},
}

CLAIM_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?(?:%|percent)")


def label(topic: str) -> str:
    return TOPICS.get(topic, {}).get("label", topic.replace("_", " ").title())


def theme_counts(texts: list[tuple[str, str]], topic: str) -> list[dict]:
    """texts: [(evidence_id, content)] -> themes with the evidence ids that match each rule (records can match several)."""
    rules = TOPICS.get(topic, {}).get("themes") or []
    out = []
    matched: set[str] = set()
    for name, pat in rules:
        rx = re.compile(pat, re.I)
        ids = [eid for eid, c in texts if rx.search(c)]
        matched.update(ids)
        if ids:
            out.append({"label": name, "records": len(ids), "evidence_ids": ids})
    other = [eid for eid, _ in texts if eid not in matched]
    if other and out:
        out.append({"label": "Other", "records": len(other), "evidence_ids": other})
    if not out and texts:
        out.append({"label": "General", "records": len(texts), "evidence_ids": [e for e, _ in texts]})
    return sorted(out, key=lambda t: -t["records"])
