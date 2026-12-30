"""AsyncCacheProvider SOLID Protocol interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class AsyncCacheProvider(Protocol):
    """Async string key-value cache with atomic counters and single-use pops."""

    async def get(self, key: str) -> str | None:
        """Return the value for `key`, or `None` if absent or expired."""
        ...

    async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        """Store `value` under `key` with an optional TTL."""
        ...

    async def put_if_absent(self, key: str, value: str, ttl_seconds: int | None = None) -> bool:
        """Atomically store `value` only if `key` does not exist; return `True` if set."""
        ...

    async def delete(self, key: str) -> bool:
        """Delete `key`, returning `True` if it existed."""
        ...

    async def pop(self, key: str) -> str | None:
        """Atomically retrieve and delete `key`, returning its value or `None`."""
        ...

    async def incr(self, key: str, ttl_seconds: int | None = None) -> int:
        """Atomically increment the counter at `key`; TTL is applied when it is created."""
        ...


__all__ = ["AsyncCacheProvider"]
