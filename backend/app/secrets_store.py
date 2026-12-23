from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Secret
from .security import decrypt_json, encrypt_json


async def store_secret(session: AsyncSession, org_id: uuid.UUID, data: dict) -> uuid.UUID:
    row = Secret(organization_id=org_id, ciphertext=encrypt_json(data))
    session.add(row)
    await session.flush()
    return row.id


async def load_secret(session: AsyncSession, ref: uuid.UUID | None) -> dict:
    if not ref:
        return {}
    row = (await session.execute(select(Secret).where(Secret.id == ref))).scalar_one_or_none()
    return decrypt_json(row.ciphertext) if row else {}
