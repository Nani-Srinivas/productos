from __future__ import annotations

from mcp.server.mcpserver import Context, MCPServer
from sqlalchemy import func, or_, select

from ..audit import audit
from ..models import EngItem
from ..policy import PolicyDenied
from ..services import approvals, external_actions
from ..services.nlp import query_terms
from ..utils import utcnow
from .base import PermissionDenied, register, scoped

SERVER = "engineering"
mcp = MCPServer("productos-engineering", instructions="Engineering context (issues, PRs, releases). Write tools need an approved, payload-bound approval.")
tool = register(mcp, SERVER)


def _view(i: EngItem, brief: bool = True) -> dict:
    d = {"id": i.id, "provider": i.provider, "kind": i.kind, "external_id": i.external_id, "title": i.title, "status": i.status,
         "labels": i.labels, "url": i.url, "updated_at": i.updated_at_src, "untrusted": True}
    d["body"] = i.body[:500] if brief else i.body
    return d


async def _search(session, ws, kind: str, query: str, status: str, limit: int) -> dict:
    terms = query_terms(query)
    q = select(EngItem).where(EngItem.workspace_id == ws, EngItem.kind == kind)
    if status:
        q = q.where(EngItem.status == status)
    if terms:
        q = q.where(or_(*[or_(EngItem.title.ilike(f"%{t}%"), EngItem.body.ilike(f"%{t}%"), func.array_to_string(EngItem.labels, " ").ilike(f"%{t}%")) for t in terms]))
    rows = (await session.execute(q.limit(200))).scalars().all()

    def score(i: EngItem) -> int:
        t, b, l = i.title.lower(), i.body.lower(), " ".join(i.labels).lower()
        return sum(2 * (x in t) + (x in b) + (x in l) for x in terms)

    rows = sorted(rows, key=lambda i: (-score(i), i.external_id))[: max(1, min(limit, 50))]
    return {"items": [_view(i) for i in rows], "count": len(rows)}


@tool("search_issues")
async def search_issues(ctx: Context, query: str = "", status: str = "", limit: int = 10) -> dict:
    """Search issues by keyword across title, body and labels."""
    async with scoped(ctx, SERVER, "search_issues") as (s, c):
        return await _search(s, c.ws, "issue", query, status, limit)


@tool("search_pull_requests")
async def search_pull_requests(ctx: Context, query: str = "", status: str = "", limit: int = 10) -> dict:
    """Search pull requests by keyword."""
    async with scoped(ctx, SERVER, "search_pull_requests") as (s, c):
        return await _search(s, c.ws, "pr", query, status, limit)


@tool("get_issue_details")
async def get_issue_details(ctx: Context, external_id: str) -> dict:
    """Full issue (or PR) record."""
    async with scoped(ctx, SERVER, "get_issue_details") as (s, c):
        i = (await s.execute(select(EngItem).where(EngItem.workspace_id == c.ws, EngItem.external_id == external_id))).scalars().first()
        return {"found": bool(i), **(_view(i, False) if i else {})}


@tool("get_release_history")
async def get_release_history(ctx: Context, limit: int = 10) -> dict:
    """Most recent releases."""
    async with scoped(ctx, SERVER, "get_release_history") as (s, c):
        rows = (await s.execute(select(EngItem).where(EngItem.workspace_id == c.ws, EngItem.kind == "release").order_by(EngItem.created_at_src.desc().nullslast()).limit(max(1, min(limit, 50))))).scalars().all()
        return {"items": [_view(i, False) for i in rows], "count": len(rows)}


# ---------------------------------------------------------------------------- approval-gated writes
async def _gated(ctx: Context, tool_name: str, action: str, payload: dict, perform) -> dict:
    async with scoped(ctx, SERVER, tool_name) as (s, c):
        try:
            ap = await approvals.lock_and_verify(s, c.approval_id, c.ws, action, payload)
        except PolicyDenied as e:
            raise PermissionDenied(str(e)) from e
        if ap.status == "executed":  # idempotent replay: never perform the write twice
            return {**(ap.execution_result or {}), "idempotent_replay": True}
        result = await perform(s)
        ap.status, ap.executed_at, ap.execution_result = "executed", utcnow(), result
        await audit(s, c.org, "approval.executed", actor_type="system", actor_id=c.actor, target_type="approval", target_id=ap.id,
                    workspace_id=c.ws, details={"action_type": action, "result": result, "payload_hash": ap.payload_hash})
        return result


@tool("create_issue")
async def create_issue(ctx: Context, project: str, title: str, description: str, labels: list[str] | None = None, metadata: dict | None = None) -> dict:
    """Create a work item. Requires a human-approved approval whose payload hash matches these arguments exactly."""
    payload = {"project": project, "title": title, "description": description, "labels": labels or [], "metadata": metadata or {}}

    async def perform(s):
        return await external_actions.create_issue(s, (await _ws(ctx)), (await _apr(ctx)), payload)

    return await _gated(ctx, "create_issue", "create_issue", payload, perform)


@tool("update_issue")
async def update_issue(ctx: Context, external_id: str, changes: dict) -> dict:
    """Modify an existing ProductOS-managed issue. Sensitive write: admin approval required."""
    payload = {"external_id": external_id, "changes": changes}

    async def perform(s):
        return await external_actions.update_issue(s, (await _ws(ctx)), payload)

    return await _gated(ctx, "update_issue", "update_issue", payload, perform)


@tool("close_issue")
async def close_issue(ctx: Context, external_id: str, reason: str = "") -> dict:
    """Close a ProductOS-managed issue. Sensitive write: admin approval required."""
    payload = {"external_id": external_id, "reason": reason}

    async def perform(s):
        return await external_actions.close_issue(s, (await _ws(ctx)), payload)

    return await _gated(ctx, "close_issue", "close_issue", payload, perform)


async def _ws(ctx: Context):
    from .base import authenticate
    return authenticate(ctx, SERVER).ws


async def _apr(ctx: Context) -> str:
    from .base import authenticate
    return authenticate(ctx, SERVER).approval_id or ""
