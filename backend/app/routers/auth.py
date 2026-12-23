from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from .. import ratelimit
from ..audit import audit
from ..db import system_session
from ..deps import Principal, principal
from ..models import Membership, Organization, User, Workspace
from ..security import create_access_token, hash_password, verify_password
from ..services.workspace_settings import DEFAULTS
from .serializers import iso, s

router = APIRouter(prefix="/auth", tags=["auth"])
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DUMMY_HASH = hash_password("not-a-real-password")  # equalises timing for unknown emails


class Signup(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL.match(v) or len(v) > 320:
            raise ValueError("invalid email")
        return v


class Login(BaseModel):
    email: str
    password: str
    organization_id: uuid.UUID | None = None


def _ws(w: Workspace) -> dict:
    return {"id": s(w.id), "name": w.name, "created_at": iso(w.created_at)}


def _user(u: User) -> dict:
    return {"id": s(u.id), "email": u.email, "name": u.name}


def _org(o: Organization) -> dict:
    return {"id": s(o.id), "name": o.name, "plan": o.plan}


async def _guard(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    if not await ratelimit.allow(f"auth:{ip}", limit=30):
        raise HTTPException(429, "too many attempts; slow down")


@router.post("/signup")
async def signup(body: Signup, request: Request) -> dict:
    await _guard(request)
    async with system_session() as db:
        if (await db.execute(select(User.id).where(User.email == body.email))).first():
            raise HTTPException(409, "an account with this email already exists")
        org = Organization(name=body.organization_name.strip())
        user = User(email=body.email, name=body.name.strip(), password_hash=hash_password(body.password))
        db.add_all([org, user])
        await db.flush()
        db.add(Membership(organization_id=org.id, user_id=user.id, role="owner"))
        ws = Workspace(organization_id=org.id, name="Default workspace", settings=dict(DEFAULTS))
        db.add(ws)
        await db.flush()
        await audit(db, org.id, "org.created", actor_type="user", actor_id=user.id, target_type="organization", target_id=org.id, workspace_id=ws.id)
        token = create_access_token(user.id, org.id, "owner")
        return {"access_token": token, "token_type": "bearer", "user": _user(user), "organization": _org(org), "workspace": _ws(ws), "role": "owner"}


@router.post("/login")
async def login(body: Login, request: Request) -> dict:
    await _guard(request)
    email = body.email.strip().lower()
    async with system_session() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
        if not user or not ok:
            raise HTTPException(401, "invalid email or password")
        q = select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at)
        if body.organization_id:
            q = q.where(Membership.organization_id == body.organization_id)
        m = (await db.execute(q)).scalars().first()
        if m is None:
            raise HTTPException(403, "no access to that organization")
        org = await db.get(Organization, m.organization_id)
        ws = (await db.execute(select(Workspace).where(Workspace.organization_id == org.id).order_by(Workspace.created_at))).scalars().first()
        await audit(db, org.id, "auth.login", actor_type="user", actor_id=user.id)
        return {"access_token": create_access_token(user.id, org.id, m.role), "token_type": "bearer", "user": _user(user), "organization": _org(org),
                "workspace": _ws(ws) if ws else None, "role": m.role}


@router.get("/me")
async def me(p: Principal = Depends(principal, scope="function")) -> dict:
    user = await p.session.get(User, p.user_id)
    org = await p.session.get(Organization, p.org_id)
    wss = (await p.session.execute(select(Workspace).order_by(Workspace.created_at))).scalars().all()
    return {"user": _user(user), "organization": _org(org), "role": p.role, "workspaces": [_ws(w) for w in wss]}
