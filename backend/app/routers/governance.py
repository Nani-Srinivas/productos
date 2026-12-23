from __future__ import annotations

import re
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..audit import audit
from ..deps import Principal, need, principal, workspace_id_q
from ..models import AuditLog, Evidence, Membership, User, Workspace
from ..policy import AGENT_ALLOW, AGENT_SCOPES, TOOLS
from ..security import ROLE_RANK, hash_password
from ..services import ingestion, lineage
from ..services.workspace_settings import merged
from .serializers import iso, s

router = APIRouter(prefix="/governance", tags=["governance"])
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
Role = Literal["viewer", "analyst", "pm", "admin", "owner"]


class MemberIn(BaseModel):
    email: str
    name: str = Field(min_length=1, max_length=200)
    role: Role
    password: str = Field(min_length=8, max_length=200)


class RoleIn(BaseModel):
    role: Role


@router.get("/audit-logs")
async def audit_logs(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(need("admin"), scope="function"), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), action: str | None = None) -> dict:
    cond = [or_(AuditLog.workspace_id == ws_id, AuditLog.workspace_id.is_(None))]
    if action:
        cond.append(AuditLog.action.like(action.replace("%", "") + "%"))
    total = (await p.session.execute(select(func.count()).select_from(AuditLog).where(*cond))).scalar_one()
    rows = list((await p.session.execute(select(AuditLog).where(*cond).order_by(AuditLog.id.desc()).limit(limit).offset(offset))).scalars())
    def _uid(v: str | None) -> uuid.UUID | None:
        try:
            return uuid.UUID((v or "").split(":")[-1])  # actor ids appear as "<uuid>" or "user:<uuid>"
        except ValueError:
            return None

    uids = {u for r in rows if r.actor_type == "user" and (u := _uid(r.actor_id))}
    names = {u.id: u.name for u in (await p.session.execute(select(User).where(User.id.in_(uids)))).scalars()} if uids else {}
    items = [{"id": r.id, "actor_type": r.actor_type, "actor_id": r.actor_id, "actor_name": names.get(_uid(r.actor_id)) if r.actor_type == "user" else None,
              "action": r.action, "target_type": r.target_type, "target_id": r.target_id, "details": r.details, "created_at": iso(r.created_at)} for r in rows]
    return {"items": items, "total": total}


@router.get("/tool-permissions")
async def tool_permissions(p: Principal = Depends(principal, scope="function")) -> list[dict]:
    out = []
    for (server, tool), (perm, desc) in sorted(TOOLS.items()):
        agents = sorted(a for a, allowed in AGENT_ALLOW.items() if (server, tool) in allowed) if perm in AGENT_SCOPES else []
        out.append({"tool": tool, "server": server, "permission": perm, "approval_required": perm not in AGENT_SCOPES, "agents_allowed": agents, "description": desc})
    return out


def _member(m: Membership, u: User) -> dict:
    return {"user_id": s(u.id), "email": u.email, "name": u.name, "role": m.role}


@router.get("/members")
async def members(p: Principal = Depends(need("admin"), scope="function")) -> list[dict]:
    rows = (await p.session.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.organization_id == p.org_id).order_by(Membership.created_at))).all()
    return [_member(m, u) for m, u in rows]


@router.post("/members")
async def add_member(body: MemberIn, p: Principal = Depends(need("admin"), scope="function")) -> dict:
    email = body.email.strip().lower()
    if not EMAIL.match(email):
        raise HTTPException(422, "invalid email")
    if ROLE_RANK[body.role] > ROLE_RANK[p.role] or (body.role == "owner" and p.role != "owner"):
        raise HTTPException(403, "you cannot grant a role higher than your own; only owners can create owners")
    user = (await p.session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        user = User(email=email, name=body.name.strip(), password_hash=hash_password(body.password))
        p.session.add(user)
        await p.session.flush()
    elif (await p.session.execute(select(Membership.id).where(Membership.organization_id == p.org_id, Membership.user_id == user.id))).first():
        raise HTTPException(409, "already a member of this organization")
    m = Membership(organization_id=p.org_id, user_id=user.id, role=body.role)
    p.session.add(m)
    await audit(p.session, p.org_id, "member.added", actor_type="user", actor_id=p.user_id, target_type="user", target_id=user.id, details={"role": body.role, "email": email})
    return _member(m, user)


@router.patch("/members/{user_id}")
async def set_role(user_id: uuid.UUID, body: RoleIn, p: Principal = Depends(need("owner"), scope="function")) -> dict:
    row = (await p.session.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.organization_id == p.org_id, Membership.user_id == user_id).with_for_update(of=Membership))).first()
    if row is None:
        raise HTTPException(404, "member not found")
    m, u = row
    if m.role == "owner" and body.role != "owner":
        owners = (await p.session.execute(select(func.count()).select_from(Membership).where(Membership.organization_id == p.org_id, Membership.role == "owner"))).scalar_one()
        if owners <= 1:
            raise HTTPException(409, "an organization must keep at least one owner")
    before, m.role = m.role, body.role
    await audit(p.session, p.org_id, "member.role_changed", actor_type="user", actor_id=p.user_id, target_type="user", target_id=user_id, details={"from": before, "to": body.role})
    return _member(m, u)


@router.post("/retention/purge")
async def purge(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(need("admin"), scope="function")) -> dict:
    ws = await p.session.get(Workspace, ws_id)
    days = int(merged(ws.settings)["retention_days"])
    out = await ingestion.purge_expired(p.session, p.org_id, ws_id, days)
    await audit(p.session, p.org_id, "governance.retention_purge", actor_type="user", actor_id=p.user_id, target_type="workspace", target_id=ws_id, workspace_id=ws_id, details={"retention_days": days, "purged": out})
    return {"purged": out}


@router.get("/evidence/{evidence_id}/dependents")
async def evidence_dependents(evidence_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    if (await p.session.get(Evidence, evidence_id)) is None:
        raise HTTPException(404, "evidence not found")
    return await lineage.dependents(p.session, [evidence_id])
