"""Small key-value abstraction: in-memory for local mode, Redis for multi-replica deployments.

Used for request rate limiting (sliding windows) and per-key spend counters, where state
must be shared across API replicas in production.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Protocol


class KVStore(Protocol):
    async def incr_float(self, key: str, amount: float, ttl_s: int) -> float: ...
    async def get_float(self, key: str) -> float: ...
    async def hit_window(self, key: str, window_s: float, now: float | None = None) -> int:
        """Record one event and return the number of events in the trailing window."""
        ...

    async def close(self) -> None: ...


class MemoryKV:
    def __init__(self) -> None:
        self._floats: dict[str, tuple[float, float]] = {}
        self._windows: dict[str, deque[float]] = defaultdict(deque)

    async def incr_float(self, key: str, amount: float, ttl_s: int) -> float:
        now = time.time()
        value, expiry = self._floats.get(key, (0.0, now + ttl_s))
        if expiry < now:
            value, expiry = 0.0, now + ttl_s
        value += amount
        self._floats[key] = (value, expiry)
        return value

    async def get_float(self, key: str) -> float:
        value, expiry = self._floats.get(key, (0.0, 0.0))
        return value if expiry >= time.time() else 0.0

    async def hit_window(self, key: str, window_s: float, now: float | None = None) -> int:
        now = time.time() if now is None else now
        q = self._windows[key]
        q.append(now)
        while q and q[0] <= now - window_s:
            q.popleft()
        return len(q)

    async def close(self) -> None:
        return None


class RedisKV:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis

        self._r = Redis.from_url(url, decode_responses=True)

    async def incr_float(self, key: str, amount: float, ttl_s: int) -> float:
        pipe = self._r.pipeline()
        pipe.incrbyfloat(key, amount)
        pipe.expire(key, ttl_s, nx=True)
        value, _ = await pipe.execute()
        return float(value)

    async def get_float(self, key: str) -> float:
        value = await self._r.get(key)
        return float(value) if value is not None else 0.0

    async def hit_window(self, key: str, window_s: float, now: float | None = None) -> int:
        now = time.time() if now is None else now
        member = f"{now:.6f}"
        pipe = self._r.pipeline()
        pipe.zremrangebyscore(key, 0, now - window_s)
        pipe.zadd(key, {member: now})
        pipe.zcard(key)
        pipe.expire(key, int(window_s) + 1)
        _, _, count, _ = await pipe.execute()
        return int(count)

    async def close(self) -> None:
        await self._r.aclose()


def make_kv(redis_url: str | None) -> KVStore:
    return RedisKV(redis_url) if redis_url else MemoryKV()
