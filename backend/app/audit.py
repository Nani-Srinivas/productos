from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog


async def audit(
    session: AsyncSession,
    org_id: uuid.UUID,
    action: str,
    *,
    actor_type: str = "system",
    actor_id: str | uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: str | uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append-only audit trail (the application DB role has no UPDATE/DELETE on this table)."""
    session.add(
        AuditLog(
            organization_id=org_id,
            workspace_id=workspace_id,
            actor_type=actor_type,
            actor_id=str(actor_id) if actor_id else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id else None,
            details=details or {},
        )
    )
