"""Sorted telemetry stream merging, binary-search windowing, and pivot selection.

Milestone 1A — Day 4 (Divide & Conquer, K-Way Merge & Binary Search).
"""

from __future__ import annotations

import heapq
import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass


def _validate_finite_float(value: float, field_name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{field_name} must be a finite number.")


def _validate_non_empty_str(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


@dataclass(frozen=True, slots=True)
class TelemetryEvent:
    """Immutable depot telemetry event ordered by monotonic/epoch `timestamp`."""

    timestamp: float
    depot_id: str
    parcel_id: str
    status: str

    def __post_init__(self) -> None:
        _validate_finite_float(self.timestamp, "timestamp")
        _validate_non_empty_str(self.depot_id, "depot_id")
        _validate_non_empty_str(self.parcel_id, "parcel_id")
        _validate_non_empty_str(self.status, "status")


class LogStreamMerger:
    """Pure-Python merge, lazy K-way stream fusion, binary search, and pivot utilities."""

    @staticmethod
    def merge_two_sorted(
        left: Sequence[TelemetryEvent],
        right: Sequence[TelemetryEvent],
    ) -> list[TelemetryEvent]:
        """Merge two timestamp-sorted sequences into one sorted list in O(n + m) time.

        Stability: when `left[i].timestamp == right[j].timestamp`, the event from `left`
        is emitted first, preserving relative order both within and across inputs.
        """
        merged: list[TelemetryEvent] = []
        i = 0
        j = 0
        len_left = len(left)
        len_right = len(right)

        while i < len_left and j < len_right:
            if left[i].timestamp <= right[j].timestamp:
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1

        if i < len_left:
            merged.extend(left[i:])
        if j < len_right:
            merged.extend(right[j:])

        return merged

    @staticmethod
    def merge_k_streams(
        streams: Sequence[Iterable[TelemetryEvent]],
    ) -> Iterator[TelemetryEvent]:
        """Lazily merge K sorted telemetry iterables in O(N log K) time and O(K) memory.

        Uses a min-heap keyed by `(timestamp, stream_index)` so at most one buffered event
        per stream resides in RAM at any time and `heapq` never compares `TelemetryEvent`
        or iterator objects directly. On equal timestamps, lower `stream_index` wins.
        """
        heap: list[tuple[float, int, TelemetryEvent, Iterator[TelemetryEvent]]] = []

        for stream_idx, stream in enumerate(streams):
            stream_iter = iter(stream)
            first_event = next(stream_iter, None)
            if first_event is not None:
                heap.append((first_event.timestamp, stream_idx, first_event, stream_iter))

        heapq.heapify(heap)

        while heap:
            _, stream_idx, event, stream_iter = heapq.heappop(heap)
            yield event
            next_event = next(stream_iter, None)
            if next_event is not None:
                heapq.heappush(
                    heap,
                    (next_event.timestamp, stream_idx, next_event, stream_iter),
                )

    @staticmethod
    def find_events_in_window(
        sorted_events: Sequence[TelemetryEvent],
        start_ts: float,
        end_ts: float,
    ) -> list[TelemetryEvent]:
        """Return all events with `start_ts <= event.timestamp <= end_ts` in O(log n + k).

        Raises:
            ValueError: If `start_ts` or `end_ts` is non-finite (or bool), or `start_ts > end_ts`.
        """
        _validate_finite_float(start_ts, "start_ts")
        _validate_finite_float(end_ts, "end_ts")
        if start_ts > end_ts:
            raise ValueError("start_ts must be less than or equal to end_ts.")

        if not sorted_events:
            return []

        left_idx = bisect_left(sorted_events, start_ts, key=lambda event: event.timestamp)
        right_idx = bisect_right(sorted_events, end_ts, key=lambda event: event.timestamp)
        return list(sorted_events[left_idx:right_idx])

    @staticmethod
    def median_of_three_index(values: Sequence[float], low: int, high: int) -> int:
        """Return the index of the median value among `low`, `mid`, and `high`.

        Defends QuickSort against O(n^2) degradation on sorted or reverse-sorted inputs
        by avoiding extreme pivot choices in O(1) time and O(1) space.

        Raises:
            ValueError: If `values` is empty, indices are out of bounds / bool / inverted,
                or any sampled value is NaN.
        """
        if isinstance(low, bool) or isinstance(high, bool):
            raise ValueError("low and high must be integer indices, not bool.")
        if not values:
            raise ValueError("values must be non-empty.")
        if low < 0 or high >= len(values) or low > high:
            raise ValueError(f"Invalid slice bounds: low={low}, high={high}, len={len(values)}.")

        mid = low + (high - low) // 2
        a = values[low]
        b = values[mid]
        c = values[high]

        if math.isnan(a) or math.isnan(b) or math.isnan(c):
            raise ValueError("Sampled values must not contain NaN.")

        if (a <= b <= c) or (c <= b <= a):
            return mid
        if (b <= a <= c) or (c <= a <= b):
            return low
        return high


__all__ = ["LogStreamMerger", "TelemetryEvent"]
