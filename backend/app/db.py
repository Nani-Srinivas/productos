"""Async engine + tenant-bound sessions.

Every session is bound to a tenant by setting PostgreSQL GUCs at the start of each transaction
(`after_begin` hook, so they survive commits). Row-Level-Security policies read those GUCs, which
makes tenant isolation a database guarantee instead of a convention in query code.
"""
from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .config import settings

engine = create_async_engine(
    settings.database_url,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    pool_recycle=1800,
)

if settings.use_pgvector:
    from pgvector.asyncpg import register_vector

    @event.listens_for(engine.sync_engine, "connect")
    def _register_vector(dbapi_connection, _record):  # pragma: no cover - needs the extension
        dbapi_connection.run_async(register_vector)


_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

_GUC_SQL = text(
    "select set_config('app.current_org', :org, true), "
    "set_config('app.current_user', :usr, true), "
    "set_config('app.system', :sys, true)"
)


def _apply_guc(session, _transaction, connection) -> None:
    info = session.info
    connection.execute(
        _GUC_SQL,
        {"org": info.get("org", ""), "usr": info.get("user", ""), "sys": info.get("system", "off")},
    )


def new_session(
    org_id: uuid.UUID | str | None, user_id: uuid.UUID | str | None = None, system: bool = False
) -> AsyncSession:
    session = _factory()
    session.info["org"] = str(org_id) if org_id else ""
    session.info["user"] = str(user_id) if user_id else ""
    session.info["system"] = "on" if system else "off"
    event.listen(session.sync_session, "after_begin", _apply_guc)
    return session


@contextlib.asynccontextmanager
async def tenant_session(
    org_id: uuid.UUID | str | None,
    user_id: uuid.UUID | str | None = None,
    *,
    system: bool = False,
) -> AsyncIterator[AsyncSession]:
    """Transactional session bound to a tenant. Commits on success, rolls back on error."""
    session = new_session(org_id, user_id, system)
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


def system_session() -> contextlib._AsyncGeneratorContextManager[AsyncSession]:
    """Cross-tenant session for the job queue, scheduler and seeding. Never use in request handlers
    that act on behalf of a user."""
    return tenant_session(None, None, system=True)


async def ping() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("select 1"))
        return True
    except Exception:
        return False


async def dispose() -> None:
    await engine.dispose()
