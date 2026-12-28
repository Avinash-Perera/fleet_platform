"""Redis and in-memory implementations of `AsyncCacheProvider`."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from redis.asyncio import Redis

from fleetpulse.dsa_core.lru_cache import DoublyLinkedLruCache


def _validate_ttl(ttl_seconds: int | None) -> None:
    if ttl_seconds is not None and (isinstance(ttl_seconds, bool) or ttl_seconds <= 0):
        raise ValueError("ttl_seconds must be a strictly positive integer or None.")


class RedisCacheProvider:
    """`redis.asyncio` adapter. The client must be created with `decode_responses=True`."""

    def __init__(self, client: Redis) -> None:
        self._redis = client

    async def get(self, key: str) -> str | None:
        value = await self._redis.get(key)
        if value is None:
            return None
        return value.decode() if isinstance(value, bytes) else str(value)

    async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        _validate_ttl(ttl_seconds)
        await self._redis.set(key, value, ex=ttl_seconds)

    async def delete(self, key: str) -> bool:
        return bool(await self._redis.delete(key))

    async def incr(self, key: str, ttl_seconds: int | None = None) -> int:
        _validate_ttl(ttl_seconds)
        # MULTI/EXEC: INCR and EXPIRE NX run atomically, so a crash between them can never
        # leave an immortal counter. NX = set the TTL only if none exists (fixed window).
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            if ttl_seconds is not None:
                pipe.expire(key, ttl_seconds, nx=True)
            results = await pipe.execute()
        return int(results[0])


class InMemoryAsyncCacheAdapter:
    """Async facade over the frozen sync `DoublyLinkedLruCache[str, str]` (offline tests)."""

    def __init__(
        self,
        capacity: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache: DoublyLinkedLruCache[str, str] = DoublyLinkedLruCache(capacity, clock=clock)
        self._clock = clock
        self._deadlines: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> str | None:
        return self._cache.get(key)

    async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        _validate_ttl(ttl_seconds)
        async with self._lock:
            self._cache.put(key, value, ttl_seconds=ttl_seconds)
            self._set_deadline(key, ttl_seconds)

    async def delete(self, key: str) -> bool:
        async with self._lock:
            self._deadlines.pop(key, None)
            return self._cache.delete(key)

    async def incr(self, key: str, ttl_seconds: int | None = None) -> int:
        _validate_ttl(ttl_seconds)
        async with self._lock:
            current = self._cache.get(key)
            if current is None:
                self._cache.put(key, "1", ttl_seconds=ttl_seconds)
                self._set_deadline(key, ttl_seconds)
                return 1
            try:
                value = int(current) + 1
            except ValueError as exc:
                raise ValueError("value is not an integer") from exc
            deadline = self._deadlines.get(key)
            remaining = None if deadline is None else max(deadline - self._clock(), 1e-9)
            self._cache.put(key, str(value), ttl_seconds=remaining)  # keep original window
            return value

    def _set_deadline(self, key: str, ttl_seconds: int | None) -> None:
        if ttl_seconds is None:
            self._deadlines.pop(key, None)
        else:
            self._deadlines[key] = self._clock() + ttl_seconds


__all__ = ["InMemoryAsyncCacheAdapter", "RedisCacheProvider"]
