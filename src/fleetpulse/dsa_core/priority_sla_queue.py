"""Binary min-heap priority + SLA deadline dispatch queue backed by `heapq`.

Milestone 1A — Day 2 (Heaps & Priority Queues).
"""

from __future__ import annotations

import heapq
from datetime import datetime

from fleetpulse.domain.models.parcel import Parcel
from fleetpulse.exceptions import EmptyStructureError


class PrioritySlaQueue:
    """Priority queue ordering `Parcel` entities by priority, SLA deadline, and FIFO order.

    Heap key tuple: `(-parcel.priority, parcel.sla_deadline, sequence_number, parcel)`:
        1. Higher `priority` (5 down to 1) sorts earlier via negated priority.
        2. Earlier `sla_deadline` breaks ties within the same priority.
        3. Monotonic `sequence_number` guarantees strict FIFO stability and ensures
           `heapq` never attempts `<` comparison on `Parcel` instances.
    """

    _heap: list[tuple[int, datetime, int, Parcel]]
    _seq: int

    def __init__(self) -> None:
        """Initialize an empty SLA priority queue."""
        self._heap = []
        self._seq = 0

    def push(self, parcel: Parcel) -> None:
        """Enqueue `parcel` into the binary heap in O(log n) time."""
        entry = (-parcel.priority, parcel.sla_deadline, self._seq, parcel)
        self._seq += 1
        heapq.heappush(self._heap, entry)

    def pop(self) -> Parcel:
        """Remove and return the highest-urgency `Parcel` in O(log n) time.

        Raises:
            EmptyStructureError: If the queue is empty.
        """
        if not self._heap:
            raise EmptyStructureError("Cannot pop from an empty PrioritySlaQueue.")
        return heapq.heappop(self._heap)[3]

    def peek(self) -> Parcel:
        """Return the highest-urgency `Parcel` without removing it in O(1) time.

        Raises:
            EmptyStructureError: If the queue is empty.
        """
        if not self._heap:
            raise EmptyStructureError("Cannot peek an empty PrioritySlaQueue.")
        return self._heap[0][3]

    def top_k_at_risk(self, k: int) -> list[Parcel]:
        """Return up to `k` highest-urgency parcels in priority order without mutating the queue.

        Raises:
            ValueError: If `k < 0` (or `k` is a `bool`).
        """
        if isinstance(k, bool) or k < 0:
            raise ValueError("k must be a non-negative integer.")
        if k == 0 or not self._heap:
            return []
        smallest = heapq.nsmallest(min(k, len(self._heap)), self._heap)
        return [entry[3] for entry in smallest]

    def is_empty(self) -> bool:
        """Return `True` if the queue contains zero parcels (O(1) time)."""
        return len(self._heap) == 0

    def clear(self) -> None:
        """Remove all parcels from the queue and reset the insertion sequence counter."""
        self._heap.clear()
        self._seq = 0

    def __len__(self) -> int:
        """Return the number of parcels currently in the queue (O(1) time)."""
        return len(self._heap)

    def __bool__(self) -> bool:
        """Return `True` iff the queue is non-empty (O(1) time)."""
        return bool(self._heap)


__all__ = ["PrioritySlaQueue"]
