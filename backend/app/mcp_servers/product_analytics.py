from __future__ import annotations

from mcp.server.mcpserver import Context, MCPServer

from ..models import Workspace
from ..services import analytics, workspace_settings
from .base import register, scoped

SERVER = "product_analytics"
mcp = MCPServer("productos-product-analytics", instructions="Deterministic SQL analytics over product events. Numbers are computed, never estimated.")
tool = register(mcp, SERVER)


@tool("get_funnel")
async def get_funnel(ctx: Context, steps: list[str] | None = None, funnel_name: str = "", days: int = 90, segment: str = "", plan: str = "") -> dict:
    """Ordered funnel conversion. Pass explicit `steps` or a configured `funnel_name`."""
    async with scoped(ctx, SERVER, "get_funnel") as (s, c):
        if not steps:
            ws = await s.get(Workspace, c.ws)
            funnels = workspace_settings.merged(ws.settings)["funnels"]
            name = funnel_name or next(iter(funnels))
            if name not in funnels:
                return {"error": f"unknown funnel '{name}'", "available": list(funnels)}
            steps = funnels[name]
        try:
            return await analytics.get_funnel(s, c.ws, steps, days, segment or None, plan or None)
        except analytics.AnalyticsError as e:
            return {"error": str(e), **({"unknown_events": e.unknown, "known_events": e.known} if e.unknown else {})}


@tool("get_retention")
async def get_retention(ctx: Context, days: int = 90, weeks: int = 4, anchor_event: str = "") -> dict:
    """Weekly retention of users after their first event."""
    async with scoped(ctx, SERVER, "get_retention") as (s, c):
        try:
            return await analytics.get_retention(s, c.ws, days, weeks, anchor_event or None)
        except analytics.AnalyticsError as e:
            return {"error": str(e), **({"unknown_events": e.unknown, "known_events": e.known} if e.unknown else {})}


@tool("get_feature_usage")
async def get_feature_usage(ctx: Context, events: list[str], days: int = 30, segment: str = "") -> dict:
    """Adoption of feature events (unique users, event counts, per-segment)."""
    async with scoped(ctx, SERVER, "get_feature_usage") as (s, c):
        try:
            return await analytics.get_feature_usage(s, c.ws, events, days, segment or None)
        except analytics.AnalyticsError as e:
            return {"error": str(e), **({"unknown_events": e.unknown, "known_events": e.known} if e.unknown else {})}


@tool("compare_cohorts")
async def compare_cohorts(ctx: Context, steps: list[str], by: str = "segment", days: int = 90) -> dict:
    """Compare funnel conversion across segments or plans."""
    async with scoped(ctx, SERVER, "compare_cohorts") as (s, c):
        try:
            return await analytics.compare_cohorts(s, c.ws, steps, by, days)
        except analytics.AnalyticsError as e:
            return {"error": str(e), **({"unknown_events": e.unknown, "known_events": e.known} if e.unknown else {})}


@tool("get_metric_trend")
async def get_metric_trend(ctx: Context, event: str, days: int = 56, grain: str = "week") -> dict:
    """Unique users and counts for an event over time."""
    async with scoped(ctx, SERVER, "get_metric_trend") as (s, c):
        try:
            return await analytics.get_metric_trend(s, c.ws, event, days, grain)
        except analytics.AnalyticsError as e:
            return {"error": str(e), **({"unknown_events": e.unknown, "known_events": e.known} if e.unknown else {})}
