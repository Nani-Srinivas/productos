from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..deps import Principal, principal, workspace_id_q
from ..models import Approval
from ..services import approvals as svc
from .serializers import approvals_json

router = APIRouter(prefix="/approvals", tags=["approvals"])


class DecideIn(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=2000)


@router.get("")
async def list_approvals(ws_id: uuid.UUID = Depends(workspace_id_q), p: Principal = Depends(principal, scope="function"), status: str | None = None) -> list[dict]:
    q = select(Approval).where(Approval.workspace_id == ws_id).order_by(Approval.created_at.desc()).limit(200)
    if status:
        q = q.where(Approval.status == status)
    return await approvals_json(p.session, list((await p.session.execute(q)).scalars()))


@router.get("/{approval_id}")
async def get_approval(approval_id: uuid.UUID, p: Principal = Depends(principal, scope="function")) -> dict:
    a = await p.session.get(Approval, approval_id)
    if a is None:
        raise HTTPException(404, "approval not found")
    return (await approvals_json(p.session, [a]))[0]


@router.post("/{approval_id}/decide")
async def decide(approval_id: uuid.UUID, body: DecideIn, p: Principal = Depends(principal, scope="function")) -> dict:
    """The required role depends on the action's permission class (write -> pm+, sensitive_write/admin -> admin+)."""
    try:
        ap = await svc.decide(p.session, approval_id, p.user_id, p.role, body.decision, body.note)
        approved = ap.status == "approved"
        await p.session.commit()  # the human decision must be durable before anything external happens
        if approved:
            await svc.execute(p.org_id, approval_id)
    except svc.ApprovalError as e:
        raise HTTPException(e.status_code, str(e)) from e
    a = await p.session.get(Approval, approval_id)
    await p.session.refresh(a)
    return (await approvals_json(p.session, [a]))[0]
