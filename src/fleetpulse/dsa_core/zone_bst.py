"""Recursive Binary Search Tree for hierarchical geographic delivery zones.

Milestone 1A — Day 3 (Binary Search Trees & Bounded Recursion).
"""

from __future__ import annotations

from collections.abc import Sequence

from fleetpulse.domain.models.delivery_zone import DeliveryZone
from fleetpulse.exceptions import RecursionDepthExceededError


class _BstNode:
    """Internal BST node storing an immutable `DeliveryZone` keyed by `zone_id`.

    Uses `__slots__` to eliminate per-node `__dict__` allocation overhead and
    allow explicit child-pointer severing on deletion and clear.
    """

    __slots__ = ("left", "right", "zone")

    zone: DeliveryZone
    left: _BstNode | None
    right: _BstNode | None

    def __init__(
        self,
        zone: DeliveryZone,
        left: _BstNode | None = None,
        right: _BstNode | None = None,
    ) -> None:
        """Initialize a BST node wrapping `zone` with optional left/right children."""
        self.zone = zone
        self.left = left
        self.right = right


class ZoneHierarchyBst:
    """Bounded-depth recursive Binary Search Tree of `DeliveryZone` entities.

    Keyed lexicographically by `zone.zone_id`. Enforces a strict `max_depth`
    ceiling (1-indexed, where root is at depth 1) during recursive insertion
    and balanced bulk construction to prevent CPython call-stack exhaustion on
    degenerate/skewed inputs.
    """

    _root: _BstNode | None
    _size: int
    _max_depth: int

    def __init__(self, max_depth: int = 64) -> None:
        """Initialize an empty `ZoneHierarchyBst` with a recursion depth ceiling.

        Args:
            max_depth: Maximum permitted node depth (root is depth `1`).
                Must be an integer `>= 1`.

        Raises:
            ValueError: If `max_depth < 1` or `max_depth` is a `bool`.
        """
        if isinstance(max_depth, bool) or max_depth < 1:
            raise ValueError("max_depth must be an integer >= 1.")

        self._root = None
        self._size = 0
        self._max_depth = max_depth

    @property
    def max_depth(self) -> int:
        """Return the configured maximum node depth ceiling."""
        return self._max_depth

    def insert(self, zone: DeliveryZone) -> None:
        """Recursively insert `zone` or overwrite an existing `zone_id` in place.

        Transactional guarantee: if inserting `zone` would exceed `max_depth`,
        `RecursionDepthExceededError` is raised before allocating a node or
        mutating any tree pointer or `len(self)`.

        Raises:
            RecursionDepthExceededError: If insertion depth exceeds `max_depth`.
        """
        self._root, inserted_new = self._insert_recursive(self._root, zone, depth=1)
        if inserted_new:
            self._size += 1

    def _insert_recursive(
        self,
        node: _BstNode | None,
        zone: DeliveryZone,
        depth: int,
    ) -> tuple[_BstNode, bool]:
        if depth > self._max_depth:
            raise RecursionDepthExceededError(
                f"BST insertion depth {depth} exceeds max_depth={self._max_depth} "
                f"for zone_id='{zone.zone_id}'."
            )

        if node is None:
            return _BstNode(zone=zone), True

        target_id = zone.zone_id
        current_id = node.zone.zone_id
        if target_id < current_id:
            node.left, inserted_new = self._insert_recursive(node.left, zone, depth + 1)
            return node, inserted_new
        if target_id > current_id:
            node.right, inserted_new = self._insert_recursive(node.right, zone, depth + 1)
            return node, inserted_new

        node.zone = zone
        return node, False

    def get(self, zone_id: str) -> DeliveryZone | None:
        """Recursively search for `zone_id` and return its `DeliveryZone`, or `None`."""
        return self._get_recursive(self._root, zone_id)

    def contains(self, zone_id: str) -> bool:
        """Recursively check whether `zone_id` exists in the BST."""
        return self._get_recursive(self._root, zone_id) is not None

    @classmethod
    def _get_recursive(cls, node: _BstNode | None, zone_id: str) -> DeliveryZone | None:
        if node is None:
            return None
        current_id = node.zone.zone_id
        if zone_id < current_id:
            return cls._get_recursive(node.left, zone_id)
        if zone_id > current_id:
            return cls._get_recursive(node.right, zone_id)
        return node.zone

    def delete(self, zone_id: str) -> bool:
        """Recursively delete `zone_id` using Hibbard deletion (right-subtree minimum).

        Handles leaf, 1-child, and 2-child nodes, explicitly severing child
        pointers on unlinked `_BstNode` instances.

        Returns:
            `True` if a matching zone was removed, `False` if `zone_id` was absent.
        """
        self._root, deleted = self._delete_recursive(self._root, zone_id)
        if deleted:
            self._size -= 1
        return deleted

    @classmethod
    def _delete_recursive(
        cls,
        node: _BstNode | None,
        zone_id: str,
    ) -> tuple[_BstNode | None, bool]:
        if node is None:
            return None, False

        current_id = node.zone.zone_id
        if zone_id < current_id:
            node.left, deleted = cls._delete_recursive(node.left, zone_id)
            return node, deleted
        if zone_id > current_id:
            node.right, deleted = cls._delete_recursive(node.right, zone_id)
            return node, deleted

        # Leaf or single-child (right only)
        if node.left is None:
            right_child = node.right
            node.right = None
            return right_child, True

        # Single-child (left only)
        if node.right is None:
            left_child = node.left
            node.left = None
            return left_child, True

        # Two-child case: replace with in-order successor (right-subtree minimum)
        node.right, successor_zone = cls._pop_min(node.right)
        node.zone = successor_zone
        return node, True

    @classmethod
    def _pop_min(cls, node: _BstNode) -> tuple[_BstNode | None, DeliveryZone]:
        """Unlink and return `(updated_subtree_root, min_zone)` in a single pass."""
        if node.left is None:
            right_child = node.right
            min_zone = node.zone
            node.right = None
            return right_child, min_zone

        node.left, min_zone = cls._pop_min(node.left)
        return node, min_zone

    def in_order(self) -> list[DeliveryZone]:
        """Return all stored zones sorted ascending by `zone_id` in O(n) time."""
        ordered: list[DeliveryZone] = []
        self._in_order_recursive(self._root, ordered)
        return ordered

    @classmethod
    def _in_order_recursive(cls, node: _BstNode | None, ordered: list[DeliveryZone]) -> None:
        if node is None:
            return
        cls._in_order_recursive(node.left, ordered)
        ordered.append(node.zone)
        cls._in_order_recursive(node.right, ordered)

    def height(self) -> int:
        """Return the node height of the BST (`0` for empty, `1` for root-only)."""
        return self._height_recursive(self._root)

    @classmethod
    def _height_recursive(cls, node: _BstNode | None) -> int:
        if node is None:
            return 0
        left_height = cls._height_recursive(node.left)
        right_height = cls._height_recursive(node.right)
        return 1 + max(left_height, right_height)

    @classmethod
    def from_sorted_zones(
        cls,
        zones: Sequence[DeliveryZone],
        max_depth: int = 64,
    ) -> ZoneHierarchyBst:
        """Build a height-balanced `ZoneHierarchyBst` from strictly sorted unique zones.

        Validates strict ascending `zone_id` order in O(n) time and O(1) space,
        then recursively bisects index ranges `[low, high]` without sequence
        slicing in O(n) time and `ceil(log2(n + 1))` height.

        Raises:
            ValueError: If `max_depth < 1` or `zones` is unsorted / contains duplicate IDs.
            RecursionDepthExceededError: If the balanced height exceeds `max_depth`.
        """
        bst = cls(max_depth=max_depth)
        total = len(zones)
        if total == 0:
            return bst

        for idx in range(1, total):
            prev_id = zones[idx - 1].zone_id
            curr_id = zones[idx].zone_id
            if curr_id <= prev_id:
                raise ValueError(
                    "zones must be strictly sorted by ascending unique zone_id "
                    f"(found '{prev_id}' followed by '{curr_id}' at index {idx})."
                )

        bst._root = cls._build_balanced(
            zones=zones,
            low=0,
            high=total - 1,
            depth=1,
            max_depth=max_depth,
        )
        bst._size = total
        return bst

    @classmethod
    def _build_balanced(
        cls,
        zones: Sequence[DeliveryZone],
        low: int,
        high: int,
        depth: int,
        max_depth: int,
    ) -> _BstNode | None:
        if low > high:
            return None
        if depth > max_depth:
            raise RecursionDepthExceededError(
                f"Balanced BST height requires depth {depth}, exceeding max_depth={max_depth}."
            )

        mid = low + (high - low) // 2
        left = cls._build_balanced(zones, low, mid - 1, depth + 1, max_depth)
        right = cls._build_balanced(zones, mid + 1, high, depth + 1, max_depth)
        return _BstNode(zone=zones[mid], left=left, right=right)

    def clear(self) -> None:
        """Remove all zones and iteratively sever every `_BstNode` child reference."""
        stack: list[_BstNode] = []
        if self._root is not None:
            stack.append(self._root)
        self._root = None
        self._size = 0

        while stack:
            node = stack.pop()
            if node.left is not None:
                stack.append(node.left)
                node.left = None
            if node.right is not None:
                stack.append(node.right)
                node.right = None

    def __contains__(self, zone_id: str) -> bool:
        """Support `zone_id in bst` membership testing via recursive lookup."""
        return self.contains(zone_id)

    def __len__(self) -> int:
        """Return the number of zones currently stored in the BST (O(1) time)."""
        return self._size

    def __bool__(self) -> bool:
        """Return `True` iff the BST is non-empty (O(1) time)."""
        return self._size > 0


__all__ = ["ZoneHierarchyBst"]

