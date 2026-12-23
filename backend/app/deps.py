"""Request dependencies: bearer auth, membership/role resolution and the per-request RLS-bound DB session.

The session handed to a handler is already bound to (organization, user) through PostgreSQL GUCs, so every query
the handler runs is filtered by Row-Level Security even if a developer forgets a WHERE clause. It commits when the
handler returns and rolls back on any exception (FastAPI runs the dependency's exit code before the response is sent)."""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import tenant_session
from .models import Membership, Workspace
from .security import decode_access_token, has_role


@dataclass
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    role: str
    session: AsyncSession

    def require(self, minimum: str) -> None:
        if not has_role(self.role, minimum):
            raise HTTPException(403, f"requires role '{minimum}' or higher (you are '{self.role}')")


def _token(authorization: str | None) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    try:
        return decode_access_token(authorization[7:].strip())
    except jwt.PyJWTError as e:
        raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"}) from e


async def principal(authorization: str | None = Header(default=None)) -> AsyncIterator[Principal]:
    claims = _token(authorization)
    try:
        user_id, org_id = uuid.UUID(claims["sub"]), uuid.UUID(claims["org"])
    except (KeyError, ValueError) as e:
        raise HTTPException(401, "malformed token") from e
    async with tenant_session(org_id, user_id) as s:
        # Authoritative role comes from the database, not the token, so demotions and removals take effect immediately.
        role = (await s.execute(select(Membership.role).where(Membership.organization_id == org_id, Membership.user_id == user_id))).scalar_one_or_none()
        if role is None:
            raise HTTPException(401, "no longer a member of this organization")
        yield Principal(user_id, org_id, role, s)


def need(minimum: str):
    """Dependency factory: `p: Principal = Depends(need('pm'))`."""

    async def dep(p: Principal = Depends(principal, scope="function")) -> Principal:
        p.require(minimum)
        return p

    return dep


async def workspace_id_q(workspace_id: uuid.UUID = Query(...), p: Principal = Depends(principal, scope="function")) -> uuid.UUID:
    return await ensure_workspace(p, workspace_id)


async def ensure_workspace(p: Principal, workspace_id: uuid.UUID) -> uuid.UUID:
    """RLS already hides other tenants' workspaces; this turns 'not visible' into a clean 404."""
    ws = (await p.session.execute(select(Workspace.id).where(Workspace.id == workspace_id))).scalar_one_or_none()
    if ws is None:
        raise HTTPException(404, "workspace not found")
    return ws


def paging(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)) -> tuple[int, int]:
    return limit, offset
