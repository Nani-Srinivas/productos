"""Human-approval gate for every external write.

Lifecycle:  pending --(human approves, role check)--> approved --(executor, exactly once)--> executed | failed
                    \\--(human rejects)--> rejected            \\--(ttl)--> expired

Guarantees:
* payload_hash binds the approval to the exact payload the human saw; any change is rejected at the MCP server.
* the executor mints the only write-class token, and only for an `approved` row.
* execution holds a row lock and is idempotent (`executed_at`), so retries and concurrent clicks never double-write.
"""
from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import audit
from ..config import settings
from ..models import Approval, Experiment
from ..policy import ACTION_TYPES, APPROVAL_ROLE, PolicyDenied
from ..security import has_role
from ..utils import payload_hash, utcnow

log = logging.getLogger(__name__)


class ApprovalError(Exception):
    def __init__(self, msg: str, status_code: int = 400):
        super().__init__(msg)
        self.status_code = status_code


async def request_approval(
    session: AsyncSession, org_id: uuid.UUID, ws_id: uuid.UUID, action_type: str, payload: dict[str, Any], *,
    requested_by: str, experiment_id: uuid.UUID | None = None, investigation_id: uuid.UUID | None = None,
) -> Approval:
    if action_type not in ACTION_TYPES:
        raise ApprovalError(f"unknown action type '{action_type}'")
    permission, _ = ACTION_TYPES[action_type]
    h = payload_hash({"action": action_type, "payload": payload})
    key = h[7:47]
    existing = (await session.execute(select(Approval).where(Approval.workspace_id == ws_id, Approval.idempotency_key == key))).scalar_one_or_none()
    if existing and existing.status not in {"rejected", "expired"}:
        return existing  # same payload asked twice -> same approval (no duplicate external writes)
    if existing:  # a rejected/expired identical request may be raised again: new key suffix
        key = f"{key[:30]}{uuid.uuid4().hex[:10]}"
    ap = Approval(
        organization_id=org_id, workspace_id=ws_id, action_type=action_type, permission=permission,
        required_role=APPROVAL_ROLE[permission], action_payload=payload, payload_hash=h, status="pending",
        requested_by=requested_by, idempotency_key=key, experiment_id=experiment_id, investigation_id=investigation_id,
        expires_at=utcnow() + timedelta(hours=settings.approval_ttl_hours),
    )
    session.add(ap)
    await session.flush()
    await audit(session, org_id, "approval.requested", actor_type="agent" if requested_by.startswith("agent:") else "user",
                actor_id=requested_by, target_type="approval", target_id=ap.id, workspace_id=ws_id,
                details={"action_type": action_type, "payload_hash": h, "permission": permission})
    return ap


async def decide(session: AsyncSession, approval_id: uuid.UUID, user_id: uuid.UUID, role: str, decision: str, note: str | None) -> Approval:
    ap = (await session.execute(select(Approval).where(Approval.id == approval_id).with_for_update())).scalar_one_or_none()
    if ap is None:
        raise ApprovalError("approval not found", 404)
    if decision not in {"approve", "reject"}:
        raise ApprovalError("decision must be approve or reject", 422)
    if not has_role(role, ap.required_role):
        raise ApprovalError(f"role '{role}' cannot decide a {ap.permission} action; requires {ap.required_role}+", 403)
    if ap.status == "pending" and ap.expires_at < utcnow():
        ap.status = "expired"
        raise ApprovalError("approval expired", 409)
    if decision == "reject":
        if ap.status != "pending":
            raise ApprovalError(f"cannot reject an approval that is {ap.status}", 409)
        ap.status = "rejected"
    else:
        if ap.status not in {"pending", "failed"}:  # 'failed' allows an explicit human retry
            raise ApprovalError(f"cannot approve an approval that is {ap.status}", 409)
        ap.status = "approved"
    ap.decided_by, ap.decided_at, ap.decision_note = user_id, utcnow(), note
    await audit(session, ap.organization_id, f"approval.{ap.status}", actor_type="user", actor_id=user_id, target_type="approval",
                target_id=ap.id, workspace_id=ap.workspace_id, details={"note": note, "payload_hash": ap.payload_hash})
    if ap.status == "rejected" and ap.experiment_id:
        await session.execute(update(Experiment).where(Experiment.id == ap.experiment_id, Experiment.status == "approved").values(status="rejected"))
    return ap


async def lock_and_verify(session: AsyncSession, approval_id: str | None, ws_id: uuid.UUID, action_type: str, payload: dict) -> Approval:
    """Called *inside the MCP write tool* (server-side enforcement). Raises PolicyDenied on any mismatch."""
    if not approval_id:
        raise PolicyDenied("write tools require an approval id")
    ap = (await session.execute(select(Approval).where(Approval.id == uuid.UUID(approval_id), Approval.workspace_id == ws_id).with_for_update())).scalar_one_or_none()
    if ap is None:
        raise PolicyDenied("approval not found in this workspace")
    if ap.action_type != action_type:
        raise PolicyDenied(f"approval is for '{ap.action_type}', not '{action_type}'")
    if ap.status not in {"approved", "executed"}:
        raise PolicyDenied(f"approval status is '{ap.status}'")
    if ap.decided_by is None:
        raise PolicyDenied("approval has no human decision")
    if payload_hash({"action": action_type, "payload": payload}) != ap.payload_hash:
        raise PolicyDenied("payload differs from what was approved")
    return ap


async def execute(org_id: uuid.UUID, approval_id: uuid.UUID) -> Approval:
    """Run the approved action through the MCP engineering server (write-scoped token minted here only)."""
    from ..db import tenant_session
    from ..mcp_client import MCPClient

    async with tenant_session(org_id) as s:
        ap = (await s.execute(select(Approval).where(Approval.id == approval_id))).scalar_one()
        if ap.status == "executed":
            return ap
        if ap.status != "approved":
            raise ApprovalError(f"approval is {ap.status}, not approved", 409)
        action, payload, ws_id = ap.action_type, dict(ap.action_payload), ap.workspace_id
        server_tool = ACTION_TYPES[action][1]
    if server_tool is None:
        raise ApprovalError(f"action '{action}' has no executor", 400)

    client = MCPClient(org_id=org_id, workspace_id=ws_id, actor=f"approval:{approval_id}")
    err: str | None = None
    result: dict | None = None
    try:
        result = await client.call_approved(server_tool[0], server_tool[1], payload, approval_id=str(approval_id))
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        log.warning("approval %s execution failed: %s", approval_id, err)

    async with tenant_session(org_id) as s:
        ap = (await s.execute(select(Approval).where(Approval.id == approval_id).with_for_update())).scalar_one()
        if err and ap.status != "executed":
            ap.status, ap.execution_result = "failed", {"error": err}
            await audit(s, org_id, "approval.execution_failed", actor_type="system", target_type="approval", target_id=approval_id, workspace_id=ws_id, details={"error": err})
            return ap
        if ap.status != "executed":  # tool normally sets this itself; reconcile if it did not
            ap.status, ap.executed_at, ap.execution_result = "executed", utcnow(), result
        await _after_execute(s, ap)  # idempotent; the `approval.executed` audit row is written once, by the write tool itself
        return ap


async def _after_execute(session: AsyncSession, ap: Approval) -> None:
    res = ap.execution_result or {}
    if ap.experiment_id and ap.action_type == "create_issue" and res.get("key"):
        exp = await session.get(Experiment, ap.experiment_id)
        if exp and not exp.external_ref:
            exp.external_ref = {"provider": res.get("provider", "internal"), "key": res["key"], "url": res.get("url")}
            if exp.status == "approved":
                exp.status = "running"


async def expire_stale(session: AsyncSession) -> int:
    r = await session.execute(update(Approval).where(Approval.status == "pending", Approval.expires_at < utcnow()).values(status="expired"))
    return r.rowcount or 0
