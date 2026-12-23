"""Fixed-window rate limiter. Uses Redis when configured, otherwise a per-process in-memory window."""
from __future__ import annotations

import time
from collections import defaultdict

from .config import settings

_redis = None
_mem: dict[str, tuple[int, int]] = defaultdict(lambda: (0, 0))


def _get_redis():
    global _redis
    if _redis is None and settings.redis_url:
        import redis.asyncio as aioredis

        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


async def allow(key: str, limit: int | None = None, window: int = 60) -> bool:
    limit = limit or settings.rate_limit_per_minute
    bucket = int(time.time() // window)
    r = _get_redis()
    if r is not None:
        try:
            k = f"rl:{key}:{bucket}"
            n = await r.incr(k)
            if n == 1:
                await r.expire(k, window + 1)
            return n <= limit
        except Exception:  # Redis outage must not take the API down
            pass
    b, n = _mem[key]
    if b != bucket:
        b, n = bucket, 0
    n += 1
    _mem[key] = (b, n)
    if len(_mem) > 50_000:
        _mem.clear()
    return n <= limit
