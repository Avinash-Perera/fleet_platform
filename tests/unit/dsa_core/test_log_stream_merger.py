"""Adversarial red-team pytest suite for `LogStreamMerger` and `TelemetryEvent`.

Covers immutable event validation, two-pointer merge stability, lazy K-way heap merging
(including infinite generators and pull-count verification), O(log n + k) inclusive window
queries via `bisect`, and QuickSort `median_of_three_index` pivot selection.
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Iterator
from dataclasses import FrozenInstanceError

import pytest

from fleetpulse.dsa_core import LogStreamMerger, TelemetryEvent


def _make_event(
    ts: float,
    depot_id: str = "DEPOT-CMB",
    parcel_id: str = "PCL-001",
    status: str = "IN_TRANSIT",
) -> TelemetryEvent:
    return TelemetryEvent(
        timestamp=ts,
        depot_id=depot_id,
        parcel_id=parcel_id,
        status=status,
    )


class TestTelemetryEventValidation:
    """Validation and immutability tests for `TelemetryEvent`."""

    def test_valid_event_is_frozen_and_slotted(self) -> None:
        event = _make_event(1_700_000_000.5, "DEPOT-KDY", "PCL-42", "DELIVERED")
        assert event.timestamp == 1_700_000_000.5
        assert not hasattr(event, "__dict__")
        with pytest.raises(FrozenInstanceError):
            event.status = "LOST"  # type: ignore[misc]

    @pytest.mark.parametrize("bad_ts", [math.nan, math.inf, -math.inf, True, False])
    def test_non_finite_or_bool_timestamp_raises(self, bad_ts: float) -> None:
        with pytest.raises(ValueError):
            _make_event(bad_ts)

    @pytest.mark.parametrize("field", ["depot_id", "parcel_id", "status"])
    @pytest.mark.parametrize("bad_str", ["", "   ", "\t\n", 123, None])
    def test_empty_or_non_string_values_raise(self, field: str, bad_str: object) -> None:
        kwargs: dict[str, object] = {
            "timestamp": 100.0,
            "depot_id": "DEPOT-CMB",
            "parcel_id": "PCL-001",
            "status": "DISPATCHED",
        }
        kwargs[field] = bad_str
        with pytest.raises(ValueError):
            TelemetryEvent(**kwargs)  # type: ignore[arg-type]


class TestMergeTwoSorted:
    """Tests for `LogStreamMerger.merge_two_sorted`."""

    def test_empty_and_single_side_merges(self) -> None:
        e1 = _make_event(10.0, parcel_id="A")
        e2 = _make_event(20.0, parcel_id="B")

        assert LogStreamMerger.merge_two_sorted([], []) == []
        assert LogStreamMerger.merge_two_sorted([e1, e2], []) == [e1, e2]
        assert LogStreamMerger.merge_two_sorted([], [e1, e2]) == [e1, e2]

    def test_preserves_stability_on_duplicate_timestamps(self) -> None:
        left = [
            _make_event(5.0, depot_id="L", parcel_id="L1"),
            _make_event(5.0, depot_id="L", parcel_id="L2"),
            _make_event(10.0, depot_id="L", parcel_id="L3"),
        ]
        right = [
            _make_event(5.0, depot_id="R", parcel_id="R1"),
            _make_event(10.0, depot_id="R", parcel_id="R2"),
            _make_event(10.0, depot_id="R", parcel_id="R3"),
        ]

        merged = LogStreamMerger.merge_two_sorted(left, right)
        assert [e.parcel_id for e in merged] == ["L1", "L2", "R1", "L3", "R2", "R3"]

    def test_randomized_merge_matches_timsort(self) -> None:
        rng = random.Random(20261221)
        left = sorted(
            [_make_event(rng.randint(0, 50) * 0.5, parcel_id=f"L-{i}") for i in range(100)],
            key=lambda e: e.timestamp,
        )
        right = sorted(
            [_make_event(rng.randint(0, 50) * 0.5, parcel_id=f"R-{i}") for i in range(120)],
            key=lambda e: e.timestamp,
        )

        merged = LogStreamMerger.merge_two_sorted(left, right)
        expected = sorted([*left, *right], key=lambda e: e.timestamp)
        assert merged == expected


class TestMergeKStreams:
    """Tests for lazy `LogStreamMerger.merge_k_streams`."""

    def test_empty_and_single_stream_cases(self) -> None:
        assert list(LogStreamMerger.merge_k_streams([])) == []
        assert list(LogStreamMerger.merge_k_streams([[], [], []])) == []

        single = [_make_event(1.0, parcel_id="P1"), _make_event(2.0, parcel_id="P2")]
        assert list(LogStreamMerger.merge_k_streams([single])) == single

    def test_duplicate_timestamps_across_streams_tie_break_by_stream_index(self) -> None:
        s0 = [
            _make_event(10.0, depot_id="D0", parcel_id="S0-A"),
            _make_event(20.0, parcel_id="S0-B"),
        ]
        s1: list[TelemetryEvent] = []
        s2 = [
            _make_event(10.0, depot_id="D2", parcel_id="S2-A"),
            _make_event(10.0, parcel_id="S2-B"),
        ]
        s3 = [
            _make_event(10.0, depot_id="D3", parcel_id="S3-A"),
            _make_event(15.0, parcel_id="S3-B"),
        ]

        merged_iter = LogStreamMerger.merge_k_streams([s0, s1, s2, s3])
        merged = []
        while True:
            event = next(
                merged_iter, None
            )  # Calls next() -> runs merge_k_streams up to `yield event`!
            if event is None:  # When all streams finish, stops!
                break
            merged.append(event)

        ## shorthand
        ## merged = list(LogStreamMerger.merge_k_streams([s0, s1, s2, s3]))

        assert [e.parcel_id for e in merged] == [
            "S0-A",
            "S2-A",
            "S2-B",
            "S3-A",
            "S3-B",
            "S0-B",
        ]

    def test_lazy_generator_streaming_does_not_buffer_all_streams(self) -> None:
        """Prove `merge_k_streams` pulls lazily and supports infinite streams."""
        pulls = {"s0": 0, "s1": 0, "s2": 0}

        def infinite_stream(name: str, start: float, step: float) -> Iterator[TelemetryEvent]:
            ts = start
            idx = 0
            while True:
                pulls[name] += 1
                yield _make_event(ts, depot_id=name, parcel_id=f"{name}-{idx}")
                ts += step
                idx += 1

        merged_iter = LogStreamMerger.merge_k_streams(
            [
                infinite_stream("s0", 0.0, 3.0),
                infinite_stream("s1", 1.0, 3.0),
                infinite_stream("s2", 2.0, 3.0),
            ]
        )

        # Before calling `next()`, generator body has not even started.
        assert pulls == {"s0": 0, "s1": 0, "s2": 0}

        # Pulling 1 item primes each stream once (1 pull each) and does NOT pull a 2nd item yet.
        first = next(merged_iter)
        assert first.timestamp == 0.0
        assert pulls == {"s0": 1, "s1": 1, "s2": 1}

        # Pull 5 more items (6 total: timestamps 0, 1, 2, 3, 4, 5).
        rest = list(itertools.islice(merged_iter, 5))
        assert [first.timestamp, *(e.timestamp for e in rest)] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
        # Total pulls across all 3 infinite streams must stay tightly bounded (at most 6 + 2 = 8).
        assert sum(pulls.values()) <= 8


class TestFindEventsInWindow:
    """Tests for `LogStreamMerger.find_events_in_window`."""

    def test_empty_events_returns_empty_list(self) -> None:
        assert LogStreamMerger.find_events_in_window([], 0.0, 100.0) == []

    def test_inclusive_boundary_and_duplicate_timestamp_queries(self) -> None:
        events = [
            _make_event(10.0, parcel_id="P0"),
            _make_event(20.0, parcel_id="P1"),
            _make_event(20.0, parcel_id="P2"),
            _make_event(25.0, parcel_id="P3"),
            _make_event(30.0, parcel_id="P4"),
            _make_event(30.0, parcel_id="P5"),
            _make_event(40.0, parcel_id="P6"),
        ]

        window = LogStreamMerger.find_events_in_window(events, 20.0, 30.0)
        assert [e.parcel_id for e in window] == ["P1", "P2", "P3", "P4", "P5"]

        # Exact point query (start_ts == end_ts)
        point = LogStreamMerger.find_events_in_window(events, 20.0, 20.0)
        assert [e.parcel_id for e in point] == ["P1", "P2"]

        # Completely before / completely after / gap between timestamps
        assert LogStreamMerger.find_events_in_window(events, 0.0, 9.999) == []
        assert LogStreamMerger.find_events_in_window(events, 40.001, 100.0) == []
        assert LogStreamMerger.find_events_in_window(events, 21.0, 24.0) == []

    @pytest.mark.parametrize(
        ("start_ts", "end_ts"),
        [
            (50.0, 10.0),
            (math.nan, 10.0),
            (0.0, math.nan),
            (-math.inf, 10.0),
            (0.0, math.inf),
            (True, 10.0),
            (0.0, False),
        ],
    )
    def test_invalid_window_bounds_raise_value_error(self, start_ts: float, end_ts: float) -> None:
        events = [_make_event(10.0)]
        with pytest.raises(ValueError):
            LogStreamMerger.find_events_in_window(events, start_ts, end_ts)


class TestMedianOfThreeIndex:
    """Tests for `LogStreamMerger.median_of_three_index`."""

    def test_sorted_and_reverse_sorted_slices_pick_midpoint(self) -> None:
        asc = [float(i) for i in range(100)]
        desc = list(reversed(asc))

        assert LogStreamMerger.median_of_three_index(asc, 0, 99) == 49
        assert LogStreamMerger.median_of_three_index(desc, 0, 99) == 49
        assert LogStreamMerger.median_of_three_index(asc, 20, 40) == 30

    @pytest.mark.parametrize(
        ("triple", "expected_idx"),
        [
            ([1.0, 2.0, 3.0], 1),
            ([3.0, 2.0, 1.0], 1),
            ([2.0, 1.0, 3.0], 0),
            ([2.0, 3.0, 1.0], 0),
            ([1.0, 3.0, 2.0], 2),
            ([3.0, 1.0, 2.0], 2),
            ([5.0, 5.0, 5.0], 1),
        ],
    )
    def test_all_three_element_permutations(
        self,
        triple: list[float],
        expected_idx: int,
    ) -> None:
        assert LogStreamMerger.median_of_three_index(triple, 0, 2) == expected_idx

    def test_single_and_two_element_slices(self) -> None:
        assert LogStreamMerger.median_of_three_index([42.0], 0, 0) == 0
        assert LogStreamMerger.median_of_three_index([10.0, 20.0], 0, 1) == 0
        assert LogStreamMerger.median_of_three_index([20.0, 10.0], 0, 1) == 0

    def test_randomized_slices_always_return_true_median(self) -> None:
        rng = random.Random(20261221)
        data = [rng.uniform(-1000.0, 1000.0) for _ in range(200)]

        for _ in range(150):
            low = rng.randint(0, len(data) - 1)
            high = rng.randint(low, len(data) - 1)
            mid = low + (high - low) // 2

            idx = LogStreamMerger.median_of_three_index(data, low, high)
            assert idx in (low, mid, high)
            sampled = sorted([data[low], data[mid], data[high]])
            assert data[idx] == sampled[1]

    def test_invalid_bounds_and_nan_raise_value_error(self) -> None:
        with pytest.raises(ValueError):
            LogStreamMerger.median_of_three_index([], 0, 0)
        with pytest.raises(ValueError):
            LogStreamMerger.median_of_three_index([1.0, 2.0, 3.0], -1, 2)
        with pytest.raises(ValueError):
            LogStreamMerger.median_of_three_index([1.0, 2.0, 3.0], 0, 3)
        with pytest.raises(ValueError):
            LogStreamMerger.median_of_three_index([1.0, 2.0, 3.0], 2, 1)
        with pytest.raises(ValueError):
            LogStreamMerger.median_of_three_index([1.0, 2.0, 3.0], True, 2)
        with pytest.raises(ValueError):
            LogStreamMerger.median_of_three_index([1.0, math.nan, 3.0], 0, 2)
