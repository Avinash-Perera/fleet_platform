"""Floyd's Tortoise & Hare cycle detection for linked delivery routes.

Milestone 1A — Day 2 (Singly-Linked Lists & Two-Pointer Algorithms).
"""

from __future__ import annotations

from fleetpulse.domain.models.route_stop import RouteStop
from fleetpulse.exceptions import CycleDetectedError


class RouteNode:
    """Singly-linked route node wrapping an immutable `RouteStop`.

    Uses `__slots__` to keep pointer-chain memory footprint minimal across
    long routes without per-instance `__dict__` allocations.
    """

    __slots__ = ("next", "stop")

    stop: RouteStop
    next: RouteNode | None

    def __init__(self, stop: RouteStop, next: RouteNode | None = None) -> None:
        """Initialize a route node for `stop` pointing to optional `next` node."""
        self.stop = stop
        self.next = next


class RouteCycleDetector:
    """Cycle detector and validator for linked `RouteNode` chains.

    Uses Floyd's Tortoise & Hare algorithm to guarantee O(n) time and O(1)
    auxiliary space without recursion-stack overflow or auxiliary hash sets.
    """

    @staticmethod
    def has_cycle(head: RouteNode | None) -> bool:
        """Return `True` iff the linked chain starting at `head` contains a cycle.

        Time Complexity: O(n).
        Space Complexity: O(1).
        """
        slow = head
        fast = head

        while slow is not None and fast is not None and fast.next is not None:
            slow = slow.next
            fast = fast.next.next
            if slow is fast:
                return True

        return False

    @staticmethod
    def find_cycle_entry(head: RouteNode | None) -> RouteNode | None:
        """Return the first `RouteNode` in the cycle, or `None` if acyclic.

        Phase 1 locates a meeting point inside the cycle (if any).
        Phase 2 resets one pointer to `head` and advances both at speed 1;
        by modular distance arithmetic, they meet at the cycle entry node.

        Time Complexity: O(n).
        Space Complexity: O(1).
        """
        slow = head
        fast = head
        meeting: RouteNode | None = None

        while slow is not None and fast is not None and fast.next is not None:
            slow = slow.next
            fast = fast.next.next
            if slow is fast:
                meeting = slow
                break

        if meeting is None:
            return None

        entry = head
        cursor: RouteNode | None = meeting
        while entry is not None and cursor is not None and entry is not cursor:
            entry = entry.next
            cursor = cursor.next

        return entry

    @staticmethod
    def validate_acyclic(head: RouteNode | None) -> None:
        """Verify that the route starting at `head` is acyclic.

        Raises:
            CycleDetectedError: Including the offending cycle-entry `stop_id`.
        """
        entry = RouteCycleDetector.find_cycle_entry(head)
        if entry is not None:
            raise CycleDetectedError(
                f"Circular route detected entering at stop_id='{entry.stop.stop_id}'."
            )


__all__ = ["RouteCycleDetector", "RouteNode"]
