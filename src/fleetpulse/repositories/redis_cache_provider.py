"""Redis and in-memory implementations of `AsyncCacheProvider`."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from redis.asyncio import Redis
from redis.exceptions import RedisError

from fleetpulse.dsa_core.lru_cache import DoublyLinkedLruCache
from fleetpulse.exceptions import RepositoryError


def _validate_ttl(ttl_seconds: int | None) -> None:
    if ttl_seconds is not None and (isinstance(ttl_seconds, bool) or ttl_seconds <= 0):
        raise ValueError("ttl_seconds must be a strictly positive integer or None.")


def _decode(value: object) -> str | None:
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


class RedisCacheProvider:
    """`redis.asyncio` adapter. The client must be created with `decode_responses=True`."""

    def __init__(self, client: Redis) -> None:
        self._redis = client

    async def get(self, key: str) -> str | None:
        try:
            return _decode(await self._redis.get(key))
        except RedisError as exc:
            raise RepositoryError("Cache read failed.") from exc

    async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        _validate_ttl(ttl_seconds)
        try:
            await self._redis.set(key, value, ex=ttl_seconds)
        except RedisError as exc:
            raise RepositoryError("Cache write failed.") from exc

    async def put_if_absent(self, key: str, value: str, ttl_seconds: int | None = None) -> bool:
        """Atomically SET `key` only if absent (`SET key value EX ttl NX`)."""
        _validate_ttl(ttl_seconds)
        try:
            return bool(await self._redis.set(key, value, ex=ttl_seconds, nx=True))
        except RedisError as exc:
            raise RepositoryError("Cache conditional write failed.") from exc

    async def delete(self, key: str) -> bool:
        try:
            return bool(await self._redis.delete(key))
        except RedisError as exc:
            raise RepositoryError("Cache delete failed.") from exc

    async def pop(self, key: str) -> str | None:
        """Atomically GET and DELETE `key` via Redis `GETDEL` (single-use ticket consumption)."""
        try:
            return _decode(await self._redis.getdel(key))
        except RedisError as exc:
            raise RepositoryError("Cache atomic pop failed.") from exc

    async def incr(self, key: str, ttl_seconds: int | None = None) -> int:
        _validate_ttl(ttl_seconds)
        # MULTI/EXEC: INCR and EXPIRE NX run atomically, so a crash between them can never
        # leave an immortal counter. NX = set the TTL only if none exists (fixed window).
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                if ttl_seconds is not None:
                    pipe.expire(key, ttl_seconds, nx=True)
                results = await pipe.execute()
            return int(results[0])
        except RedisError as exc:
            raise RepositoryError("Cache counter increment failed.") from exc


class InMemoryAsyncCacheAdapter:
    """Async facade over the frozen sync `DoublyLinkedLruCache[str, str]` (offline tests)."""

    def __init__(
        self,
        capacity: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache: DoublyLinkedLruCache[str, str] = DoublyLinkedLruCache(capacity, clock=clock)
        self._clock = clock
        self._capacity = capacity
        self._deadlines: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> str | None:
        async with self._lock:
            value = self._cache.get(key)
            if value is None:
                self._deadlines.pop(key, None)
            return value

    async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        _validate_ttl(ttl_seconds)
        async with self._lock:
            self._prune_deadlines()
            self._cache.put(key, value, ttl_seconds=ttl_seconds)
            self._set_deadline(key, ttl_seconds)

    async def put_if_absent(self, key: str, value: str, ttl_seconds: int | None = None) -> bool:
        """Atomically store `value` only when `key` is absent or expired."""
        _validate_ttl(ttl_seconds)
        async with self._lock:
            if self._cache.get(key) is not None:
                return False
            self._prune_deadlines()
            self._cache.put(key, value, ttl_seconds=ttl_seconds)
            self._set_deadline(key, ttl_seconds)
            return True

    async def delete(self, key: str) -> bool:
        async with self._lock:
            self._deadlines.pop(key, None)
            return self._cache.delete(key)

    async def pop(self, key: str) -> str | None:
        """Atomically retrieve and delete `key` under the adapter lock."""
        async with self._lock:
            value = self._cache.get(key)
            self._deadlines.pop(key, None)
            if value is None:
                return None
            self._cache.delete(key)
            return value

    async def incr(self, key: str, ttl_seconds: int | None = None) -> int:
        _validate_ttl(ttl_seconds)
        async with self._lock:
            self._prune_deadlines()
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

    def _prune_deadlines(self) -> None:
        if len(self._deadlines) <= self._capacity:
            now = self._clock()
            expired = [k for k, dl in self._deadlines.items() if now >= dl]
            for k in expired:
                self._deadlines.pop(k, None)
            return
        # Bound metadata size strictly if LRU evicted older keys before their deadlines elapsed.
        now = self._clock()
        self._deadlines = {k: dl for k, dl in self._deadlines.items() if now < dl}
        if len(self._deadlines) > self._capacity:
            excess = len(self._deadlines) - self._capacity
            for k in list(self._deadlines)[:excess]:
                self._deadlines.pop(k, None)

    def _set_deadline(self, key: str, ttl_seconds: int | None) -> None:
        if ttl_seconds is None:
            self._deadlines.pop(key, None)
        else:
            self._deadlines[key] = self._clock() + ttl_seconds


__all__ = ["InMemoryAsyncCacheAdapter", "RedisCacheProvider"]
