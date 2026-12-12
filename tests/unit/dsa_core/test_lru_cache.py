"""Adversarial red-team pytest suite for `DoublyLinkedLruCache`.

Covers `CacheProvider` Protocol conformance, `capacity=1` edge cases, in-place key
updates without capacity growth, TTL boundary expiration, `weakref` node/payload GC
verification, `tracemalloc` zero-leak stress across 10k operations, and a 20-thread
concurrent contention harness.
"""

from __future__ import annotations

import gc
import threading
import tracemalloc
import weakref

import pytest

from fleetpulse.domain.interfaces.cache_provider import CacheProvider
from fleetpulse.dsa_core.lru_cache import DoublyLinkedLruCache


class _FakeClock:
    """Deterministic controllable monotonic clock for TTL boundary tests."""

    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _TrackedPayload:
    """Heap-allocated object supporting `weakref` for cyclic-GC leak checks."""

    def __init__(self, label: str) -> None:
        self.label = label


class TestDoublyLinkedLruCache:
    """Red-team tests for `DoublyLinkedLruCache`."""

    def test_conforms_to_cache_provider_protocol(self) -> None:
        cache: DoublyLinkedLruCache[str, int] = DoublyLinkedLruCache(capacity=4)
        assert isinstance(cache, CacheProvider)
        assert cache.capacity == 4
        assert cache.hits == 0
        assert cache.misses == 0
        assert cache.evictions == 0
        assert cache.hit_ratio == 0.0

    @pytest.mark.parametrize("bad_capacity", [0, -1, -100, True, False])
    def test_invalid_capacity_raises_value_error(self, bad_capacity: int) -> None:
        with pytest.raises(ValueError):
            DoublyLinkedLruCache[str, int](capacity=bad_capacity)

    @pytest.mark.parametrize(
        "bad_ttl",
        [0.0, -0.001, -5.0, float("inf"), float("-inf"), float("nan")],
    )
    def test_invalid_ttl_raises_value_error(self, bad_ttl: float) -> None:
        with pytest.raises(ValueError):
            DoublyLinkedLruCache[str, int](capacity=2, default_ttl_seconds=bad_ttl)

        cache: DoublyLinkedLruCache[str, int] = DoublyLinkedLruCache(capacity=2)
        with pytest.raises(ValueError):
            cache.put("k", 1, ttl_seconds=bad_ttl)

    def test_capacity_one_eviction_and_hit_miss_stats(self) -> None:
        cache: DoublyLinkedLruCache[str, str] = DoublyLinkedLruCache(capacity=1)

        assert cache.get("missing") is None
        assert cache.misses == 1
        assert cache.hit_ratio == 0.0

        cache.put("k1", "v1")
        assert len(cache) == 1
        assert cache.get("k1") == "v1"
        assert cache.hits == 1
        assert cache.hit_ratio == pytest.approx(0.5)

        cache.put("k2", "v2")
        assert len(cache) == 1
        assert cache.evictions == 1
        assert cache.get("k1") is None
        assert cache.get("k2") == "v2"
        assert cache.hits == 2
        assert cache.misses == 2
        assert cache.hit_ratio == pytest.approx(0.5)

    def test_update_existing_key_does_not_grow_or_evict(self) -> None:
        cache: DoublyLinkedLruCache[str, int] = DoublyLinkedLruCache(capacity=2)
        cache.put("a", 1)
        cache.put("b", 2)

        # Updating "a" must keep size == 2, avoid eviction, and promote "a" to MRU.
        cache.put("a", 100)
        assert len(cache) == 2
        assert cache.evictions == 0

        # Inserting "c" must now evict "b" (the LRU), not "a".
        cache.put("c", 3)
        assert len(cache) == 2
        assert cache.evictions == 1
        assert cache.get("b") is None
        assert cache.get("a") == 100
        assert cache.get("c") == 3

    def test_get_promotes_to_mru_over_fifo(self) -> None:
        cache: DoublyLinkedLruCache[str, int] = DoublyLinkedLruCache(capacity=3)
        cache.put("k1", 1)
        cache.put("k2", 2)
        cache.put("k3", 3)

        # Touch k1 -> order MRU..LRU becomes k1, k3, k2
        assert cache.get("k1") == 1

        cache.put("k4", 4)
        assert cache.get("k2") is None
        assert cache.get("k1") == 1
        assert cache.get("k3") == 3
        assert cache.get("k4") == 4
        assert cache.evictions == 1

    def test_delete_and_clear_behavior(self) -> None:
        cache: DoublyLinkedLruCache[str, int] = DoublyLinkedLruCache(capacity=3)
        assert cache.delete("absent") is False

        cache.put("x", 10)
        cache.put("y", 20)
        assert cache.delete("x") is True
        assert cache.delete("x") is False
        assert len(cache) == 1
        assert cache.get("x") is None
        assert cache.get("y") == 20

        cache.clear()
        assert len(cache) == 0
        assert cache.get("y") is None

        # Cache remains reusable after clear()
        cache.put("z", 30)
        assert len(cache) == 1
        assert cache.get("z") == 30

    def test_ttl_expiration_on_get_put_len_and_purge(self) -> None:
        clock = _FakeClock(initial=100.0)
        cache: DoublyLinkedLruCache[str, str] = DoublyLinkedLruCache(
            capacity=2,
            default_ttl_seconds=10.0,
            clock=clock,
        )

        cache.put("default", "v1")
        cache.put("short", "v2", ttl_seconds=2.5)
        assert len(cache) == 2

        # Just before short TTL expires
        clock.advance(2.499)
        assert cache.get("short") == "v2"
        assert len(cache) == 2

        # Exact boundary: expires_at == 102.5
        clock.advance(0.001)
        assert len(cache) == 1
        assert cache.get("short") is None
        assert cache.get("default") == "v1"

        # Let default expire, then put new entry -> must not count as capacity eviction
        cache.put("b", "v3", ttl_seconds=5.0)
        clock.advance(10.0)
        evictions_before = cache.evictions
        cache.put("fresh", "v4")
        assert cache.evictions == evictions_before
        assert cache.purge_expired() == 1
        assert len(cache) == 1
        assert cache.get("fresh") == "v4"

    def test_evicted_deleted_and_cleared_nodes_sever_cycles_for_gc(self) -> None:
        """Eviction, deletion, and clear must leave zero cyclic references."""
        cache: DoublyLinkedLruCache[str, _TrackedPayload] = DoublyLinkedLruCache(capacity=2)

        p1 = _TrackedPayload("p1")
        p2 = _TrackedPayload("p2")
        p3 = _TrackedPayload("p3")
        p4 = _TrackedPayload("p4")
        ref_p1 = weakref.ref(p1)
        ref_p2 = weakref.ref(p2)
        ref_p3 = weakref.ref(p3)
        ref_p4 = weakref.ref(p4)

        cache.put("k1", p1)
        cache.put("k2", p2)
        del p1, p2

        # Evict k1 by inserting k3
        cache.put("k3", p3)
        del p3
        gc.collect()
        assert ref_p1() is None

        # Delete k2 explicitly
        assert cache.delete("k2") is True
        gc.collect()
        assert ref_p2() is None

        # Clear remaining entries (k3 and k4)
        cache.put("k4", p4)
        del p4
        cache.clear()
        gc.collect()
        assert ref_p3() is None
        assert ref_p4() is None

    def test_tracemalloc_zero_leak_across_10k_operations(self) -> None:
        """10,000+ put/get/delete/evict operations must not leak node memory."""
        cache: DoublyLinkedLruCache[int, str] = DoublyLinkedLruCache(capacity=128)

        # Warm up allocator & internal structures
        for i in range(500):
            cache.put(i, f"warm-{i}")
            _ = cache.get(i)
        cache.clear()
        gc.collect()

        tracemalloc.start()
        try:
            snap_before = tracemalloc.take_snapshot()

            for i in range(10_000):
                key = i % 256
                cache.put(key, f"payload-{i}")
                _ = cache.get(key)
                if i % 5 == 0:
                    cache.delete((i + 1) % 256)

            cache.clear()
            gc.collect()
            snap_after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        stats = snap_after.compare_to(snap_before, "lineno")
        net_bytes_diff = sum(stat.size_diff for stat in stats)
        assert net_bytes_diff < 64 * 1024, f"Potential memory leak detected: {net_bytes_diff} bytes"

    def test_20_thread_concurrent_stress(self) -> None:
        """20 concurrent threads hammering put/get/delete/len must preserve invariants."""
        capacity = 64
        cache: DoublyLinkedLruCache[int, int] = DoublyLinkedLruCache(
            capacity=capacity,
            default_ttl_seconds=0.05,
        )
        num_threads = 20
        ops_per_thread = 500
        start_barrier = threading.Barrier(num_threads)
        errors: list[BaseException] = []
        errors_lock = threading.Lock()

        def worker(tid: int) -> None:
            try:
                start_barrier.wait(timeout=5.0)
                for step in range(ops_per_thread):
                    key = (tid * 17 + step) % 100
                    cache.put(key, tid * 10_000 + step)
                    _ = cache.get((key + 3) % 100)
                    if step % 4 == 0:
                        cache.delete((key + 7) % 100)
                    if step % 25 == 0:
                        assert len(cache) <= capacity
            except BaseException as exc:  # pragma: no cover - captured for assertion
                with errors_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15.0)
            assert not thread.is_alive(), "Worker thread deadlocked during stress test"

        assert errors == []
        assert len(cache) <= capacity
        assert 0.0 <= cache.hit_ratio <= 1.0
        assert cache.hits + cache.misses > 0

        cache.clear()
        assert len(cache) == 0
