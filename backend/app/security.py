"""Authentication, role checks, MCP scoped tokens and encrypted secret storage."""
from __future__ import annotations

import base64
import hashlib
import time
import uuid
from typing import Any

import bcrypt
import jwt
from cryptography.fernet import Fernet

from .config import settings

ROLE_RANK = {"viewer": 0, "analyst": 1, "pm": 2, "admin": 3, "owner": 4}


def has_role(role: str, minimum: str) -> bool:
    return ROLE_RANK.get(role, -1) >= ROLE_RANK[minimum]


# --------------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode()[:72], hashed.encode())
    except ValueError:
        return False


# --------------------------------------------------------------------------- user access tokens
def create_access_token(user_id: uuid.UUID, org_id: uuid.UUID, role: str) -> str:
    now = int(time.time())
    payload = {
        "sub": str(user_id),
        "org": str(org_id),
        "role": role,
        "iat": now,
        "exp": now + settings.access_token_minutes * 60,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(
        token, settings.jwt_secret, algorithms=["HS256"], audience=settings.jwt_audience, issuer=settings.jwt_issuer
    )


# --------------------------------------------------------------------------- MCP scoped tokens
def mcp_audience(server: str) -> str:
    return f"mcp:{server}"


def create_mcp_token(
    *,
    server: str,
    org_id: uuid.UUID | str,
    workspace_id: uuid.UUID | str,
    actor: str,
    scopes: list[str],
    investigation_id: str | None = None,
    agent_run_id: str | None = None,
    approval_id: str | None = None,
    ttl: int | None = None,
) -> str:
    """Short-lived, tenant-bound, audience-bound token. The audience is the MCP server name, so a token
    minted for one server is rejected by every other server (token audience validation)."""
    now = int(time.time())
    payload = {
        "sub": actor,
        "org": str(org_id),
        "ws": str(workspace_id),
        "scopes": scopes,
        "inv": investigation_id,
        "run": agent_run_id,
        "apr": approval_id,
        "iat": now,
        "exp": now + (ttl or settings.mcp_token_seconds),
        "iss": settings.jwt_issuer,
        "aud": mcp_audience(server),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_mcp_token(token: str, server: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=["HS256"],
        audience=mcp_audience(server),
        issuer=settings.jwt_issuer,
    )


# --------------------------------------------------------------------------- secrets at rest
def _fernet() -> Fernet:
    if settings.secrets_key:
        return Fernet(settings.secrets_key.encode())
    digest = hashlib.sha256(("productos-secrets:" + settings.jwt_secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_json(data: dict) -> bytes:
    import json

    return _fernet().encrypt(json.dumps(data).encode())


def decrypt_json(blob: bytes) -> dict:
    import json

    return json.loads(_fernet().decrypt(blob))


def hmac_hex(secret: str, body: bytes) -> str:
    import hmac

    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
