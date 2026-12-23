"""LangGraph checkpointer lifecycle. `postgres` persists graph state so an interrupted investigation resumes from its last
superstep; `memory` is for tests/single-process dev (state is lost on restart, DB rows stay consistent)."""
from __future__ import annotations

import logging

from langgraph.checkpoint.memory import InMemorySaver

from ..config import settings

log = logging.getLogger(__name__)
_saver = None
_pool = None


async def init() -> None:
    global _saver, _pool
    if _saver is not None:
        return
    if settings.checkpointer == "postgres":
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        # Owner DSN: the checkpoint tables are created by the saver itself (DDL), which the RLS application role may not do.
        _pool = AsyncConnectionPool(settings.psycopg_dsn, max_size=10, open=False, kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        await _pool.open()
        _saver = AsyncPostgresSaver(_pool)
        await _saver.setup()
        log.info("LangGraph checkpointer: postgres")
    else:
        _saver = InMemorySaver()
        log.info("LangGraph checkpointer: in-memory")


def get():
    if _saver is None:
        raise RuntimeError("checkpointer not initialised")
    return _saver


async def close() -> None:
    global _saver, _pool
    if _pool is not None:
        await _pool.close()
    _saver = _pool = None
