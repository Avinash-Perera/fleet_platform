"""Adversarial red-team pytest suite for `ZoneHierarchyBst`.

Covers empty-tree invariants, `max_depth` validation, duplicate `zone_id` overwrites,
all three Hibbard deletion cases (leaf, 1-child, 2-child including root replacement
with right-subtree minimum), O(n) `from_sorted_zones` height bounds and input
validation, transactional `RecursionDepthExceededError` rollback on skewed inputs,
`weakref` GC reference severing, `tracemalloc` leak checks, randomized invariant
fuzzing, and concurrent read stress.
"""

from __future__ import annotations

import gc
import math
import random
import threading
import tracemalloc
import weakref

import pytest

from fleetpulse.domain.models.delivery_zone import DeliveryZone
from fleetpulse.dsa_core import ZoneHierarchyBst
from fleetpulse.dsa_core.zone_bst import _BstNode
from fleetpulse.exceptions import RecursionDepthExceededError


class _WeakRefZone(DeliveryZone):
    """Non-slotted `DeliveryZone` subclass enabling `weakref.ref` GC verification."""


def _make_zone(
    zone_id: str,
    *,
    name: str | None = None,
    region: str = "Western Province",
    parent_zone_id: str | None = None,
    sla_target_minutes: int = 120,
) -> DeliveryZone:
    return DeliveryZone(
        zone_id=zone_id,
        name=name or f"Zone {zone_id}",
        region=region,
        parent_zone_id=parent_zone_id,
        sla_target_minutes=sla_target_minutes,
    )


def _assert_bst_invariants(bst: ZoneHierarchyBst) -> None:
    """Recursively verify strict BST ordering, depth ceiling, size, and height."""

    def _walk(
        node: _BstNode | None,
        low_bound: str | None,
        high_bound: str | None,
        depth: int,
    ) -> tuple[int, int]:
        if node is None:
            return 0, 0

        assert depth <= bst.max_depth, f"Node depth {depth} exceeds max_depth={bst.max_depth}"
        key = node.zone.zone_id
        if low_bound is not None:
            assert key > low_bound, f"BST invariant violated: {key!r} <= low_bound {low_bound!r}"
        if high_bound is not None:
            assert key < high_bound, f"BST invariant violated: {key!r} >= high_bound {high_bound!r}"

        left_count, left_height = _walk(node.left, low_bound, key, depth + 1)
        right_count, right_height = _walk(node.right, key, high_bound, depth + 1)
        return 1 + left_count + right_count, 1 + max(left_height, right_height)

    total_nodes, computed_height = _walk(bst._root, None, None, depth=1)
    assert total_nodes == len(bst)
    assert computed_height == bst.height()

    ordered = bst.in_order()
    assert len(ordered) == len(bst)
    ordered_ids = [z.zone_id for z in ordered]
    assert ordered_ids == sorted(ordered_ids)
    assert len(set(ordered_ids)) == len(ordered_ids)


class TestZoneHierarchyBst:
    """Red-team tests for `_BstNode` and `ZoneHierarchyBst`."""

    def test_package_reexport_and_bst_node_slots(self) -> None:
        from fleetpulse.dsa_core.zone_bst import ZoneHierarchyBst as DirectBst

        assert ZoneHierarchyBst is DirectBst
        assert _BstNode.__slots__ == ("left", "right", "zone")

        node = _BstNode(_make_zone("Z-001"))
        assert not hasattr(node, "__dict__")
        with pytest.raises(AttributeError):
            node.extra_field = "forbidden"  # type: ignore[attr-defined]

    def test_empty_tree_invariants(self) -> None:
        bst = ZoneHierarchyBst()
        assert len(bst) == 0
        assert bool(bst) is False
        assert bst.height() == 0
        assert bst.max_depth == 64
        assert bst.get("Z-001") is None
        assert bst.contains("Z-001") is False
        assert ("Z-001" in bst) is False
        assert bst.delete("Z-001") is False
        assert bst.in_order() == []

        bst.clear()
        assert len(bst) == 0
        assert bst.height() == 0
        _assert_bst_invariants(bst)

    @pytest.mark.parametrize("bad_depth", [0, -1, -64, True, False])
    def test_invalid_max_depth_raises_value_error(self, bad_depth: int) -> None:
        with pytest.raises(ValueError):
            ZoneHierarchyBst(max_depth=bad_depth)

        with pytest.raises(ValueError):
            ZoneHierarchyBst.from_sorted_zones([], max_depth=bad_depth)

    def test_single_root_lifecycle(self) -> None:
        bst = ZoneHierarchyBst(max_depth=1)
        root_zone = _make_zone("LK-CMB-01", name="Colombo Fort")

        bst.insert(root_zone)
        assert len(bst) == 1
        assert bool(bst) is True
        assert bst.height() == 1
        assert bst.get("LK-CMB-01") == root_zone
        assert bst.contains("LK-CMB-01") is True
        assert "LK-CMB-01" in bst
        assert bst.in_order() == [root_zone]
        _assert_bst_invariants(bst)

        # With max_depth=1, inserting any child at depth 2 must fail cleanly
        with pytest.raises(RecursionDepthExceededError):
            bst.insert(_make_zone("LK-CMB-02"))
        assert len(bst) == 1

        assert bst.delete("LK-CMB-01") is True
        assert bst.delete("LK-CMB-01") is False
        assert len(bst) == 0
        assert bool(bst) is False
        assert bst.height() == 0

    def test_insert_duplicate_overwrite_without_len_inflation_and_sorted_in_order(self) -> None:
        bst = ZoneHierarchyBst()
        raw_ids = [
            "LK-CMB-04",
            "LK-CMB-02",
            "LK-CMB-06",
            "LK-CMB-01",
            "LK-CMB-03",
            "LK-CMB-05",
            "LK-CMB-07",
        ]
        for zid in raw_ids:
            bst.insert(_make_zone(zid, name=f"Initial {zid}", sla_target_minutes=120))

        assert len(bst) == 7
        assert bst.height() == 3
        assert [z.zone_id for z in bst.in_order()] == sorted(raw_ids)
        _assert_bst_invariants(bst)

        # Overwrite both root and a deeper leaf with updated metadata
        updated_root = _make_zone(
            "LK-CMB-04",
            name="Bambalapitiya Express Hub",
            sla_target_minutes=45,
        )
        updated_leaf = _make_zone(
            "LK-CMB-03",
            name="Kollupitiya Priority Hub",
            sla_target_minutes=60,
        )
        bst.insert(updated_root)
        bst.insert(updated_leaf)

        assert len(bst) == 7
        assert bst.get("LK-CMB-04") == updated_root
        assert bst.get("LK-CMB-03") == updated_leaf
        ordered = bst.in_order()
        assert [z.zone_id for z in ordered] == sorted(raw_ids)
        assert ordered[2] == updated_leaf
        assert ordered[3] == updated_root
        _assert_bst_invariants(bst)

    def test_delete_leaf_one_child_and_two_child_including_root(self) -> None:
        """Verify all 3 BST deletion cases (leaf, 1-child L/R, 2-child internal & root)."""
        bst = ZoneHierarchyBst()
        # Construct a tree covering every structural deletion case:
        #                 Z-050
        #               /       \
        #           Z-025       Z-075
        #           /   \       /   \
        #       Z-010  Z-035  Z-060  Z-090
        #          \    /        \
        #        Z-015 Z-030    Z-065
        for zid in [
            "Z-050",
            "Z-025",
            "Z-075",
            "Z-010",
            "Z-035",
            "Z-060",
            "Z-090",
            "Z-015",
            "Z-030",
            "Z-065",
        ]:
            bst.insert(_make_zone(zid))

        assert len(bst) == 10
        _assert_bst_invariants(bst)

        # Absent key deletion
        assert bst.delete("Z-999") is False
        assert len(bst) == 10

        # Case 1: Leaf deletion (Z-090 has no children)
        assert bst.delete("Z-090") is True
        assert bst.contains("Z-090") is False
        assert len(bst) == 9
        _assert_bst_invariants(bst)

        # Case 2a: 1-child (right-only) deletion (Z-010 has only right child Z-015)
        assert bst.delete("Z-010") is True
        assert bst.contains("Z-010") is False
        assert bst.contains("Z-015") is True
        assert len(bst) == 8
        _assert_bst_invariants(bst)

        # Case 2b: 1-child (left-only) deletion (Z-035 has only left child Z-030)
        assert bst.delete("Z-035") is True
        assert bst.contains("Z-035") is False
        assert bst.contains("Z-030") is True
        assert len(bst) == 7
        _assert_bst_invariants(bst)

        # Case 3a: 2-child root deletion where right-subtree minimum (Z-060) sits down
        # the left spine of Z-075 AND itself has a right child (Z-065)!
        assert bst._root is not None
        assert bst._root.zone.zone_id == "Z-050"
        assert bst.delete("Z-050") is True
        assert bst.contains("Z-050") is False
        assert bst._root is not None
        assert bst._root.zone.zone_id == "Z-060"
        assert len(bst) == 6
        _assert_bst_invariants(bst)

        # Case 3b: 2-child root deletion where right child (Z-075) only has left child Z-065;
        # re-insert Z-085 so Z-075 has two children, then delete root Z-060 (replaced by Z-065).
        bst.insert(_make_zone("Z-085"))
        assert bst.delete("Z-060") is True
        assert bst._root is not None
        assert bst._root.zone.zone_id == "Z-065"
        _assert_bst_invariants(bst)

        # Case 3c: 2-child internal node where right child itself is the minimum (Z-025 -> Z-030)
        assert bst.delete("Z-025") is True
        assert bst.contains("Z-025") is False
        assert [z.zone_id for z in bst.in_order()] == [
            "Z-015",
            "Z-030",
            "Z-065",
            "Z-075",
            "Z-085",
        ]
        _assert_bst_invariants(bst)

    @pytest.mark.parametrize("count", [0, 1, 2, 7, 15, 31, 63, 100])
    def test_from_sorted_zones_builds_height_balanced_bst(self, count: int) -> None:
        zones = [_make_zone(f"Z-{idx:04d}") for idx in range(1, count + 1)]
        bst = ZoneHierarchyBst.from_sorted_zones(zones)

        assert len(bst) == count
        if count == 0:
            assert bst.height() == 0
            assert bool(bst) is False
        else:
            max_balanced_height = math.ceil(math.log2(count + 1))
            assert bst.height() <= max_balanced_height
            if count in (15, 63):
                assert bst.height() == max_balanced_height
            assert bool(bst) is True

        assert bst.in_order() == zones
        for zone in zones:
            assert bst.get(zone.zone_id) == zone
            assert bst.contains(zone.zone_id) is True
        _assert_bst_invariants(bst)

    def test_from_sorted_zones_rejects_unsorted_or_duplicate_zones(self) -> None:
        z1 = _make_zone("Z-001")
        z2 = _make_zone("Z-002")
        z2_dup = _make_zone("Z-002", name="Duplicate Z-002")
        z3 = _make_zone("Z-003")

        # Unsorted (descending / out-of-order pair)
        with pytest.raises(ValueError):
            ZoneHierarchyBst.from_sorted_zones([z3, z2, z1])

        with pytest.raises(ValueError):
            ZoneHierarchyBst.from_sorted_zones([z1, z3, z2])

        # Adjacent duplicate
        with pytest.raises(ValueError):
            ZoneHierarchyBst.from_sorted_zones([z1, z2, z2_dup, z3])

        # Non-adjacent duplicate (caught via transitivity because z1 < z2 is violated later)
        with pytest.raises(ValueError):
            ZoneHierarchyBst.from_sorted_zones([z1, z2, z1])

        # Balanced height 4 for 15 zones exceeds max_depth=3
        fifteen_zones = [_make_zone(f"Z-{idx:03d}") for idx in range(1, 16)]
        with pytest.raises(RecursionDepthExceededError):
            ZoneHierarchyBst.from_sorted_zones(fifteen_zones, max_depth=3)

    def test_skewed_insertion_respects_max_depth_and_leaves_tree_unchanged(self) -> None:
        bst = ZoneHierarchyBst(max_depth=5)
        zones = [_make_zone(f"Z-{idx:03d}") for idx in range(1, 11)]

        # Z-001 .. Z-005 occupy depths 1 .. 5
        for zone in zones[:5]:
            bst.insert(zone)

        assert len(bst) == 5
        assert bst.height() == 5
        _assert_bst_invariants(bst)

        # Updating Z-005 at exact depth == max_depth (5) must still succeed without growing len
        updated_z5 = _make_zone("Z-005", name="Updated Depth-5 Leaf")
        bst.insert(updated_z5)
        assert len(bst) == 5
        assert bst.get("Z-005") == updated_z5

        # Z-006 .. Z-010 all require depth 6 > max_depth=5 -> must raise and leave len == 5
        for skewed_zone in zones[5:]:
            with pytest.raises(RecursionDepthExceededError):
                bst.insert(skewed_zone)
            assert len(bst) == 5
            assert bst.height() == 5
            assert bst.contains(skewed_zone.zone_id) is False

        assert [z.zone_id for z in bst.in_order()] == [
            "Z-001",
            "Z-002",
            "Z-003",
            "Z-004",
            "Z-005",
        ]
        _assert_bst_invariants(bst)

        # Tree remains operational for insertions within max_depth (left of root at depth 2)
        bst.insert(_make_zone("Z-000"))
        assert len(bst) == 6
        assert bst.height() == 5
        _assert_bst_invariants(bst)

    def test_delete_and_clear_sever_references_for_gc(self) -> None:
        bst = ZoneHierarchyBst()
        z_root = _WeakRefZone(zone_id="Z-050", name="Root", region="Western")
        z_left = _WeakRefZone(zone_id="Z-025", name="Left", region="Western")
        z_right = _WeakRefZone(zone_id="Z-075", name="Right", region="Western")
        z_leaf = _WeakRefZone(zone_id="Z-010", name="Leaf", region="Western")

        ref_root = weakref.ref(z_root)
        ref_left = weakref.ref(z_left)
        ref_right = weakref.ref(z_right)
        ref_leaf = weakref.ref(z_leaf)

        for zone in (z_root, z_left, z_right, z_leaf):
            bst.insert(zone)
        del z_root, z_left, z_right, z_leaf, zone

        # Delete 2-child root Z-050 -> Z-050 payload must be collectible immediately
        assert bst.delete("Z-050") is True
        gc.collect()
        assert ref_root() is None

        # Delete leaf Z-010 -> collectible immediately
        assert bst.delete("Z-010") is True
        gc.collect()
        assert ref_leaf() is None

        # Clear remaining tree -> all remaining zones collectible immediately
        bst.clear()
        gc.collect()
        assert ref_left() is None
        assert ref_right() is None
        assert len(bst) == 0
        assert bst.height() == 0

        # Reusable after clear()
        bst.insert(_make_zone("Z-100"))
        assert len(bst) == 1
        assert bst.height() == 1

    def test_tracemalloc_zero_leak_across_10k_operations(self) -> None:
        bst = ZoneHierarchyBst(max_depth=64)
        pool = [_make_zone(f"Z-{idx:04d}") for idx in range(63)]

        # Warm up allocator
        warm = ZoneHierarchyBst.from_sorted_zones(pool)
        warm.clear()
        gc.collect()

        tracemalloc.start()
        try:
            snap_before = tracemalloc.take_snapshot()

            rng = random.Random(20261215)
            order = list(range(len(pool)))
            for cycle in range(160):
                rng.shuffle(order)
                for idx in order:
                    bst.insert(pool[idx])
                # Overwrite a subset and delete half, then clear (~15k total BST ops)
                for idx in order[:16]:
                    bst.insert(
                        _make_zone(
                            pool[idx].zone_id,
                            name=f"Cycle-{cycle}-{idx}",
                        )
                    )
                for idx in order[:32]:
                    assert bst.delete(pool[idx].zone_id) is True
                bst.clear()

            gc.collect()
            snap_after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        stats = snap_after.compare_to(snap_before, "lineno")
        net_bytes_diff = sum(stat.size_diff for stat in stats)
        assert net_bytes_diff < 64 * 1024, f"Potential memory leak detected: {net_bytes_diff} bytes"

    def test_randomized_insert_and_full_delete_preserves_bst_invariants(self) -> None:
        rng = random.Random(1042)
        zones = [_make_zone(f"Z-{idx:04d}") for idx in range(96)]
        shuffled_insert = list(zones)
        rng.shuffle(shuffled_insert)

        bst = ZoneHierarchyBst(max_depth=64)
        for zone in shuffled_insert:
            bst.insert(zone)
        assert len(bst) == 96
        _assert_bst_invariants(bst)

        shuffled_delete = list(zones)
        rng.shuffle(shuffled_delete)
        for remaining, zone in enumerate(shuffled_delete, start=1):
            assert bst.delete(zone.zone_id) is True
            assert bst.delete(zone.zone_id) is False
            assert len(bst) == 96 - remaining
            _assert_bst_invariants(bst)

        assert len(bst) == 0
        assert bst.height() == 0

    def test_concurrent_readers_on_shared_balanced_bst(self) -> None:
        zones = [_make_zone(f"Z-{idx:03d}") for idx in range(1, 64)]
        bst = ZoneHierarchyBst.from_sorted_zones(zones)
        expected_ids = [z.zone_id for z in zones]

        num_threads = 16
        barrier = threading.Barrier(num_threads)
        errors: list[BaseException] = []
        errors_lock = threading.Lock()

        def reader(tid: int) -> None:
            try:
                barrier.wait(timeout=5.0)
                for step in range(200):
                    target = zones[(tid * 13 + step) % len(zones)]
                    assert bst.get(target.zone_id) == target
                    assert bst.contains(target.zone_id) is True
                    assert bst.contains("Z-999") is False
                    if step % 50 == 0:
                        assert len(bst) == 63
                        assert bst.height() == 6
                        assert [z.zone_id for z in bst.in_order()] == expected_ids
            except BaseException as exc:  # pragma: no cover
                with errors_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=reader, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10.0)
            assert not thread.is_alive()

        assert errors == []
