"""Authorization policy as code. Model output can never alter anything in this file.

* TOOLS: every MCP tool, its permission class and description (single source of truth, also served by
  GET /governance/tool-permissions).
* AGENT_ALLOW: which tools each agent may call. Agents get tokens with scopes read/analyze/draft only;
  write-class scopes are minted exclusively by the approval executor after a human decision.
* APPROVAL_ROLE: the minimum human role that may approve each permission class."""
from __future__ import annotations

PERMISSION_ORDER = ["read", "analyze", "draft", "write", "sensitive_write", "admin"]
AGENT_SCOPES = ["read", "analyze", "draft"]
APPROVAL_ROLE = {"write": "pm", "sensitive_write": "admin", "admin": "admin"}

TOOLS: dict[tuple[str, str], tuple[str, str]] = {
    ("customer_data", "search_feedback"): ("read", "Search customer feedback"),
    ("customer_data", "get_feedback_by_id"): ("read", "Retrieve an original feedback/ticket record"),
    ("customer_data", "search_support_tickets"): ("read", "Search support records"),
    ("customer_data", "get_customer_segments"): ("read", "Retrieve approved, aggregated segment data"),
    ("customer_data", "get_feedback_trends"): ("analyze", "Aggregate recurring themes"),
    ("product_analytics", "get_funnel"): ("analyze", "Query funnel conversion"),
    ("product_analytics", "get_retention"): ("analyze", "Analyze retention"),
    ("product_analytics", "get_feature_usage"): ("analyze", "Measure feature adoption"),
    ("product_analytics", "compare_cohorts"): ("analyze", "Compare customer groups"),
    ("product_analytics", "get_metric_trend"): ("analyze", "Analyze metric changes"),
    ("engineering", "search_issues"): ("read", "Search Jira/Linear issues"),
    ("engineering", "get_issue_details"): ("read", "Read issue information"),
    ("engineering", "search_pull_requests"): ("read", "Find related PRs"),
    ("engineering", "get_release_history"): ("read", "Retrieve release information"),
    ("engineering", "create_issue"): ("write", "Create an approved work item"),
    ("engineering", "update_issue"): ("sensitive_write", "Modify an existing issue"),
    ("engineering", "close_issue"): ("sensitive_write", "Close an issue"),
    ("market_intelligence", "search_market_sources"): ("read", "Search approved market sources"),
    ("market_intelligence", "get_competitor_profile"): ("read", "Retrieve competitor data"),
    ("market_intelligence", "compare_product_features"): ("analyze", "Compare documented features"),
    ("market_intelligence", "get_source_details"): ("read", "Retrieve an original source"),
}

_CV = {("customer_data", t) for (s, t) in TOOLS if s == "customer_data"}
_PA = {("product_analytics", t) for (s, t) in TOOLS if s == "product_analytics"}
_ENG_READ = {("engineering", t) for t in ("search_issues", "get_issue_details", "search_pull_requests", "get_release_history")}
_MKT = {("market_intelligence", t) for (s, t) in TOOLS if s == "market_intelligence"}

AGENT_ALLOW: dict[str, set[tuple[str, str]]] = {
    "orchestrator": set(),
    "customer_voice": _CV,
    "analytics": _PA,
    "technical_context": _ENG_READ,
    "market_intelligence": _MKT,
    "opportunity_experiment": {("customer_data", "get_customer_segments"), ("product_analytics", "get_funnel"), ("product_analytics", "get_feature_usage")},
}

ACTION_TYPES: dict[str, tuple[str, tuple[str, str] | None]] = {
    "create_issue": ("write", ("engineering", "create_issue")),
    "update_issue": ("sensitive_write", ("engineering", "update_issue")),
    "close_issue": ("sensitive_write", ("engineering", "close_issue")),
    "change_integration_permissions": ("admin", None),
}


class PolicyDenied(Exception):
    pass


def permission_of(server: str, tool: str) -> str:
    try:
        return TOOLS[(server, tool)][0]
    except KeyError as e:
        raise PolicyDenied(f"unknown tool {server}.{tool}") from e


def check_agent_call(agent: str, server: str, tool: str) -> str:
    """Return the tool's permission class or raise PolicyDenied. Anything not explicitly allowed is denied."""
    perm = permission_of(server, tool)
    if (server, tool) not in AGENT_ALLOW.get(agent, set()):
        raise PolicyDenied(f"agent '{agent}' is not allowed to call {server}.{tool}")
    if perm not in AGENT_SCOPES:
        raise PolicyDenied(f"agents cannot use '{perm}' tools; {server}.{tool} requires human approval")
    return perm


def servers() -> list[str]:
    return sorted({s for s, _ in TOOLS})
