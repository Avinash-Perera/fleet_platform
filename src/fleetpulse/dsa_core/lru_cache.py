"""Thread-safe O(1) Doubly-Linked LRU Cache with per-entry TTL expiration.

Milestone 1A — Day 2 (Linked Lists, Hash Maps & Concurrency).
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from typing import cast


class _DListNode[K, V]:
    """Internal doubly-linked node for `DoublyLinkedLruCache`.

    Uses `__slots__` to avoid per-node `__dict__` allocation overhead and allow
    explicit `prev`/`next` severing so CPython cyclic GC never retains cycles.
    """

    __slots__ = ("expires_at", "key", "next", "prev", "value")

    key: K
    value: V
    expires_at: float | None
    prev: _DListNode[K, V] | None
    next: _DListNode[K, V] | None

    def __init__(
        self,
        key: K,
        value: V,
        expires_at: float | None = None,
    ) -> None:
        """Initialize a node holding `key`, `value`, and optional `expires_at`."""
        self.key = key
        self.value = value
        self.expires_at = expires_at
        self.prev = None
        self.next = None


class DoublyLinkedLruCache[K, V]:
    """Thread-safe O(1) LRU cache backed by a doubly-linked list and hash map.

    Conforms structurally to `fleetpulse.domain.interfaces.CacheProvider[K, V]`.

    Invariants:
        - `_head.next` points to the Most Recently Used (MRU) node (or `_tail` when empty).
        - `_tail.prev` points to the Least Recently Used (LRU) node (or `_head` when empty).
        - Every non-sentinel node in the list is indexed in `_nodes[node.key]`.
        - Every removed, evicted, or cleared node has `prev = None` and `next = None`.
    """

    _capacity: int
    _default_ttl_seconds: float | None
    _clock: Callable[[], float]
    _lock: threading.RLock
    _nodes: dict[K, _DListNode[K, V]]
    _head: _DListNode[K, V]
    _tail: _DListNode[K, V]
    _hits: int
    _misses: int
    _evictions: int

    def __init__(
        self,
        capacity: int,
        default_ttl_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize an empty LRU cache.

        Args:
            capacity: Maximum number of entries retained before LRU eviction.
                Must be a positive integer (`> 0`).
            default_ttl_seconds: Optional default time-to-live in seconds.
                When provided, must be finite and strictly positive.
            clock: Monotonic clock callable returning seconds as a `float`.

        Raises:
            ValueError: If `capacity <= 0` or `default_ttl_seconds` is non-finite / `<= 0`.
        """
        if isinstance(capacity, bool) or capacity <= 0:
            raise ValueError("capacity must be a strictly positive integer.")
        if default_ttl_seconds is not None:
            self._validate_ttl(default_ttl_seconds, "default_ttl_seconds")

        self._capacity = capacity
        self._default_ttl_seconds = default_ttl_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self._nodes = {}

        # Sentinel dummy nodes eliminate None boundary checks during insert/unlink.
        self._head = _DListNode(key=cast(K, None), value=cast(V, None))
        self._tail = _DListNode(key=cast(K, None), value=cast(V, None))
        self._head.next = self._tail
        self._tail.prev = self._head

        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @staticmethod
    def _validate_ttl(ttl_seconds: float, field_name: str) -> None:
        if not math.isfinite(ttl_seconds) or ttl_seconds <= 0.0:
            raise ValueError(f"{field_name} must be a finite, strictly positive float.")

    @staticmethod
    def _is_expired(node: _DListNode[K, V], now: float) -> bool:
        return node.expires_at is not None and now >= node.expires_at

    def _add_to_front(self, node: _DListNode[K, V]) -> None:
        """Insert `node` immediately after `_head` (MRU position) in O(1) time."""
        first = self._head.next
        if first is None:  # pragma: no cover - invariant guard
            raise RuntimeError("LRU cache sentinel chain corrupted.")
        node.prev = self._head
        node.next = first
        self._head.next = node
        first.prev = node

    @staticmethod
    def _unlink(node: _DListNode[K, V]) -> None:
        """Detach `node` from its neighbors and sever references in O(1) time."""
        prev_node = node.prev
        next_node = node.next
        if prev_node is not None:
            prev_node.next = next_node
        if next_node is not None:
            next_node.prev = prev_node
        node.prev = None
        node.next = None

    def _move_to_front(self, node: _DListNode[K, V]) -> None:
        """Promote an existing linked node to MRU position in O(1) time."""
        self._unlink(node)
        self._add_to_front(node)

    def _remove_node(self, node: _DListNode[K, V]) -> None:
        """Remove `node` from both the hash map and doubly-linked list in O(1) time."""
        self._nodes.pop(node.key, None)
        self._unlink(node)

    def get(self, key: K) -> V | None:
        """Return the cached value for `key`, or `None` if absent or expired (O(1))."""
        with self._lock:
            node = self._nodes.get(key)
            if node is None:
                self._misses += 1
                return None

            now = self._clock()
            if self._is_expired(node, now):
                self._remove_node(node)
                self._misses += 1
                return None

            self._move_to_front(node)
            self._hits += 1
            return node.value

    def put(self, key: K, value: V, ttl_seconds: float | None = None) -> None:
        """Insert or update `key` with an optional per-entry TTL in seconds (O(1)).

        Raises:
            ValueError: If `ttl_seconds` is provided and non-finite or `<= 0`.
        """
        if ttl_seconds is not None:
            self._validate_ttl(ttl_seconds, "ttl_seconds")

        effective_ttl = self._default_ttl_seconds if ttl_seconds is None else ttl_seconds

        with self._lock:
            expires_at = None if effective_ttl is None else self._clock() + effective_ttl

            existing = self._nodes.get(key)
            if existing is not None:
                existing.value = value
                existing.expires_at = expires_at
                self._move_to_front(existing)
                return

            if len(self._nodes) >= self._capacity:
                lru_node = self._tail.prev
                if lru_node is not None and lru_node is not self._head:
                    now = self._clock()
                    was_expired = self._is_expired(lru_node, now)
                    self._remove_node(lru_node)
                    if not was_expired:
                        self._evictions += 1

            new_node = _DListNode(key=key, value=value, expires_at=expires_at)
            self._nodes[key] = new_node
            self._add_to_front(new_node)

    def delete(self, key: K) -> bool:
        """Delete `key` if present, returning `True` if an entry was removed (O(1))."""
        with self._lock:
            node = self._nodes.get(key)
            if node is None:
                return False
            self._remove_node(node)
            return True

    def purge_expired(self) -> int:
        """Remove all expired entries and return the number purged."""
        with self._lock:
            now = self._clock()
            purged = 0
            current = self._tail.prev
            while current is not None and current is not self._head:
                prev_node = current.prev
                if self._is_expired(current, now):
                    self._remove_node(current)
                    purged += 1
                current = prev_node
            return purged

    def clear(self) -> None:
        """Evict all entries and explicitly sever all doubly-linked node pointers."""
        with self._lock:
            current = self._head.next
            while current is not None and current is not self._tail:
                next_node = current.next
                current.prev = None
                current.next = None
                current = next_node

            self._head.next = self._tail
            self._tail.prev = self._head
            self._nodes.clear()

    def __len__(self) -> int:
        """Return the number of non-expired entries currently stored in the cache."""
        with self._lock:
            self.purge_expired()
            return len(self._nodes)

    @property
    def capacity(self) -> int:
        """Return the configured maximum capacity of the cache."""
        return self._capacity

    @property
    def hits(self) -> int:
        """Return total cache hits recorded since initialization."""
        with self._lock:
            return self._hits

    @property
    def misses(self) -> int:
        """Return total cache misses (including expired lookups) since initialization."""
        with self._lock:
            return self._misses

    @property
    def evictions(self) -> int:
        """Return total capacity-driven LRU evictions since initialization."""
        with self._lock:
            return self._evictions

    @property
    def hit_ratio(self) -> float:
        """Return cache hit ratio in `[0.0, 1.0]` (`0.0` when no lookups occurred)."""
        with self._lock:
            total = self._hits + self._misses
            if total == 0:
                return 0.0
            return self._hits / total


__all__ = ["DoublyLinkedLruCache"]
