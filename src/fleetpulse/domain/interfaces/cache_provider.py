"""CacheProvider SOLID Protocol interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class CacheProvider[K, V](Protocol):
    """Key-value cache contract implemented by both custom LRU and Redis adapters."""

    def get(self, key: K) -> V | None:
        """Return the cached value for `key`, or `None` if absent or expired."""
        ...

    def put(self, key: K, value: V, ttl_seconds: float | None = None) -> None:
        """Insert or update `key` with an optional per-entry TTL in seconds."""
        ...

    def delete(self, key: K) -> bool:
        """Delete `key` if present, returning `True` if an entry was removed."""
        ...

    def clear(self) -> None:
        """Evict all entries from the cache."""
        ...

    def __len__(self) -> int:
        """Return the number of currently stored entries."""
        ...


__all__ = ["CacheProvider"]
