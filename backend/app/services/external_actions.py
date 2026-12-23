"""Performs approved external writes. Called ONLY from the engineering MCP server after server-side approval checks.

Providers: `internal` (default, stores the work item in ProductOS so the whole flow works without third-party
accounts), `linear`, `jira`. Linear/Jira calls use the vendor APIs but have not been run against live accounts
here. They embed a marker (`productos-approval:<id>`) and look it up before creating, so a crash between the vendor
call and our DB commit cannot produce a duplicate issue on retry."""
from __future__ import annotations

import logging
import uuid
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import EngItem, Integration
from ..secrets_store import load_secret
from ..utils import utcnow

log = logging.getLogger(__name__)


async def _provider(session: AsyncSession, ws_id: uuid.UUID) -> tuple[str, dict, dict]:
    integ = (await session.execute(select(Integration).where(Integration.workspace_id == ws_id, Integration.kind == "engineering",
                                                              Integration.status == "active", Integration.provider.in_(["linear", "jira"])))).scalars().first()
    if not integ:
        return "internal", {}, {}
    return integ.provider, integ.config or {}, await load_secret(session, integ.credentials_ref)


def marker(approval_id: str) -> str:
    return f"productos-approval:{approval_id}"


async def create_issue(session: AsyncSession, ws_id: uuid.UUID, approval_id: str, payload: dict[str, Any]) -> dict:
    provider, cfg, creds = await _provider(session, ws_id)
    desc = f"{payload['description']}\n\n---\n{marker(approval_id)}"
    if provider == "linear":
        return await _linear_create(cfg, creds, payload, desc, approval_id)
    if provider == "jira":
        return await _jira_create(cfg, creds, payload, desc, approval_id)
    key = "PROD-" + approval_id.replace("-", "")[:6].upper()  # deterministic per approval => idempotent
    url = f"/experiments?issue={key}"
    await session.execute(pg_insert(EngItem).values(
        organization_id=(await _org(session, ws_id)), workspace_id=ws_id, provider="internal", kind="issue", external_id=key,
        title=payload["title"], body=desc, status="open", labels=payload.get("labels", []), url=url,
        created_at_src=utcnow(), updated_at_src=utcnow(), meta={"project": payload.get("project"), **(payload.get("metadata") or {})},
    ).on_conflict_do_nothing())
    return {"provider": "internal", "key": key, "url": url, "created": True}


async def _org(session: AsyncSession, ws_id: uuid.UUID) -> uuid.UUID:
    from ..models import Workspace
    return (await session.get(Workspace, ws_id)).organization_id


async def update_issue(session: AsyncSession, ws_id: uuid.UUID, payload: dict[str, Any]) -> dict:
    item = (await session.execute(select(EngItem).where(EngItem.workspace_id == ws_id, EngItem.provider == "internal", EngItem.external_id == payload["external_id"]))).scalar_one_or_none()
    if item is None:
        return {"updated": False, "error": "issue not found or not managed by ProductOS"}
    ch = payload.get("changes", {})
    for f in ("title", "body", "status", "labels"):
        if f in ch:
            setattr(item, f, ch[f])
    item.updated_at_src = utcnow()
    return {"updated": True, "key": item.external_id, "provider": "internal"}


async def close_issue(session: AsyncSession, ws_id: uuid.UUID, payload: dict[str, Any]) -> dict:
    return await update_issue(session, ws_id, {"external_id": payload["external_id"], "changes": {"status": "done"}}) | {"closed": True}


# ---------------------------------------------------------------------------- vendors
async def _linear_create(cfg: dict, creds: dict, payload: dict, desc: str, approval_id: str) -> dict:
    key, team = creds.get("api_key"), cfg.get("team_id")
    if not (key and team):
        raise ValueError("linear integration needs api_key and config.team_id")
    async with httpx.AsyncClient(timeout=30, headers={"Authorization": key}) as c:
        q = 'query($m:String!){ issues(first:1, filter:{description:{contains:$m}}){ nodes{ identifier url } } }'
        found = (await c.post("https://api.linear.app/graphql", json={"query": q, "variables": {"m": marker(approval_id)}})).json()
        nodes = ((found.get("data") or {}).get("issues") or {}).get("nodes") or []
        if nodes:
            return {"provider": "linear", "key": nodes[0]["identifier"], "url": nodes[0]["url"], "created": False}
        m = 'mutation($i:IssueCreateInput!){ issueCreate(input:$i){ success issue{ identifier url } } }'
        r = await c.post("https://api.linear.app/graphql", json={"query": m, "variables": {"i": {"teamId": team, "title": payload["title"], "description": desc}}})
        r.raise_for_status()
        issue = r.json()["data"]["issueCreate"]["issue"]
        return {"provider": "linear", "key": issue["identifier"], "url": issue["url"], "created": True}


async def _jira_create(cfg: dict, creds: dict, payload: dict, desc: str, approval_id: str) -> dict:
    base, email, token, project = cfg.get("base_url"), creds.get("email"), creds.get("api_token"), cfg.get("project_key")
    if not (base and email and token and project):
        raise ValueError("jira integration needs base_url, project_key, email and api_token")
    base = base.rstrip("/")
    async with httpx.AsyncClient(timeout=30, auth=(email, token)) as c:
        r = await c.get(f"{base}/rest/api/3/search", params={"jql": f'project = {project} AND text ~ "{marker(approval_id)}"', "maxResults": 1})
        if r.status_code == 200 and r.json().get("issues"):
            k = r.json()["issues"][0]["key"]
            return {"provider": "jira", "key": k, "url": f"{base}/browse/{k}", "created": False}
        body = {"fields": {"project": {"key": project}, "summary": payload["title"], "issuetype": {"name": cfg.get("issue_type", "Task")},
                           "description": {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": desc[:30000]}]}]}}}
        r = await c.post(f"{base}/rest/api/3/issue", json=body)
        r.raise_for_status()
        k = r.json()["key"]
        return {"provider": "jira", "key": k, "url": f"{base}/browse/{k}", "created": True}
