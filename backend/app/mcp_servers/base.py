"""Shared plumbing for ProductOS MCP servers.

Every tool: (1) authenticates a short-lived JWT whose *audience is this server*, (2) checks the token's
scopes cover the tool's permission class, (3) opens a DB session bound to the token's tenant so Row-Level
Security applies, (4) returns JSON. MCP servers are NOT the only security boundary: the application also
enforces policy before calling (see mcp_client.py) and the database enforces tenancy."""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import jwt
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..db import tenant_session
from ..policy import TOOLS
from ..security import decode_mcp_token

TOKEN_META_KEY = "productos/token"


class PermissionDenied(ToolError):
    """Surfaced to the client as an error whose message starts with PERMISSION_DENIED."""

    def __init__(self, msg: str):
        super().__init__(f"PERMISSION_DENIED: {msg}")


@dataclasses.dataclass
class Claims:
    org: uuid.UUID
    ws: uuid.UUID
    actor: str
    scopes: list[str]
    investigation_id: str | None
    agent_run_id: str | None
    approval_id: str | None


def _extract_token(ctx: Context) -> str | None:
    headers = ctx.headers
    if headers:
        auth = headers.get("authorization") or headers.get("Authorization")
        if auth and auth.lower().startswith("bearer "):
            return auth.split(" ", 1)[1].strip()
    meta = getattr(ctx.request_context, "meta", None)
    if meta is not None:
        try:
            return meta[TOKEN_META_KEY]
        except (KeyError, TypeError):
            return getattr(meta, "model_extra", {}).get(TOKEN_META_KEY) if hasattr(meta, "model_extra") else None
    return None


def authenticate(ctx: Context, server: str) -> Claims:
    token = _extract_token(ctx)
    if not token:
        raise PermissionDenied("missing token")
    try:
        c = decode_mcp_token(token, server)  # verifies signature, expiry, issuer AND audience == this server
    except jwt.PyJWTError as e:
        raise PermissionDenied(f"invalid token: {type(e).__name__}") from e
    return Claims(org=uuid.UUID(c["org"]), ws=uuid.UUID(c["ws"]), actor=c["sub"], scopes=list(c.get("scopes", [])),
                  investigation_id=c.get("inv"), agent_run_id=c.get("run"), approval_id=c.get("apr"))


@contextlib.asynccontextmanager
async def scoped(ctx: Context, server: str, tool: str) -> AsyncIterator[tuple[Any, Claims]]:
    perm = TOOLS[(server, tool)][0]
    claims = authenticate(ctx, server)
    if perm not in claims.scopes:
        raise PermissionDenied(f"token scopes {claims.scopes} do not allow '{perm}' tool {server}.{tool}")
    async with tenant_session(claims.org, None) as session:
        yield session, claims


def jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    return obj


def register(server: MCPServer, server_name: str) -> Callable[[str], Callable]:
    """@register(srv, 'customer_data')('search_feedback') – ties the function to the policy table."""

    def with_name(tool: str) -> Callable:
        perm, desc = TOOLS[(server_name, tool)]

        def deco(fn: Callable) -> Callable:
            async def wrapper(*a: Any, **kw: Any) -> dict:
                return jsonable(await fn(*a, **kw))

            wrapper.__name__ = tool
            wrapper.__doc__ = f"[{perm}] {desc}"
            wrapper.__annotations__ = {**fn.__annotations__, "return": dict}
            import functools
            functools.update_wrapper(wrapper, fn)
            wrapper.__name__ = tool
            wrapper.__doc__ = f"[{perm}] {desc}. {fn.__doc__ or ''}".strip()
            server.tool(name=tool, description=wrapper.__doc__)(wrapper)
            return wrapper

        return deco

    return with_name


def parse_result(text: str) -> dict:
    return json.loads(text)
