"""Adversarial red-team pytest suite for `PrioritySlaQueue`.

Covers empty queue errors, priority ordering (5 before 1), SLA deadline tie-breaking
including mixed-timezone aware datetimes, FIFO stability on identical priority+deadline,
non-destructive `top_k_at_risk` boundary cases, and randomized stress invariants.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from fleetpulse.domain.models.parcel import Parcel
from fleetpulse.dsa_core.priority_sla_queue import PrioritySlaQueue
from fleetpulse.exceptions import EmptyStructureError

_COLOMBO_TZ = timezone(timedelta(hours=5, minutes=30))


def _make_parcel(
    parcel_id: str,
    *,
    priority: int = 1,
    sla_deadline: datetime | None = None,
) -> Parcel:
    return Parcel(
        parcel_id=parcel_id,
        zone_id="LK-CMB-01",
        weight_kg=2.5,
        delivery_fee=Decimal("450.00"),
        sla_deadline=sla_deadline or datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC),
        priority=priority,
    )


class TestPrioritySlaQueue:
    """Red-team tests for `PrioritySlaQueue`."""

    def test_empty_queue_invariants_and_errors(self) -> None:
        queue = PrioritySlaQueue()
        assert len(queue) == 0
        assert queue.is_empty() is True
        assert bool(queue) is False
        assert queue.top_k_at_risk(3) == []

        with pytest.raises(EmptyStructureError):
            queue.pop()
        with pytest.raises(EmptyStructureError):
            queue.peek()

    def test_single_parcel_lifecycle(self) -> None:
        queue = PrioritySlaQueue()
        parcel = _make_parcel("PCL-001", priority=3)

        queue.push(parcel)
        assert len(queue) == 1
        assert queue.is_empty() is False
        assert bool(queue) is True
        assert queue.peek() == parcel
        assert len(queue) == 1

        assert queue.pop() == parcel
        assert len(queue) == 0
        assert queue.is_empty() is True

        with pytest.raises(EmptyStructureError):
            queue.pop()

    def test_highest_priority_ordered_first(self) -> None:
        queue = PrioritySlaQueue()
        base_sla = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

        for prio in [1, 4, 2, 5, 3]:
            queue.push(_make_parcel(f"PCL-P{prio}", priority=prio, sla_deadline=base_sla))

        popped_priorities = [queue.pop().priority for _ in range(5)]
        assert popped_priorities == [5, 4, 3, 2, 1]

    def test_sla_deadline_tie_breaking_including_mixed_timezones(self) -> None:
        queue = PrioritySlaQueue()
        # 10:00+05:30 == 04:30 UTC (earliest)
        t_colombo_early = datetime(2026, 12, 10, 10, 0, 0, tzinfo=_COLOMBO_TZ)
        t_utc_mid = datetime(2026, 12, 10, 5, 0, 0, tzinfo=UTC)
        t_utc_late = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)

        queue.push(_make_parcel("LATE", priority=4, sla_deadline=t_utc_late))
        queue.push(_make_parcel("EARLY-CMB", priority=4, sla_deadline=t_colombo_early))
        queue.push(_make_parcel("MID", priority=4, sla_deadline=t_utc_mid))

        assert [queue.pop().parcel_id for _ in range(3)] == ["EARLY-CMB", "MID", "LATE"]

    def test_equal_priority_and_deadline_preserves_fifo_stability(self) -> None:
        """Sequence counter must guarantee FIFO order without comparing `Parcel` objects."""
        queue = PrioritySlaQueue()
        shared_deadline = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)

        expected_ids = [f"PCL-{i:03d}" for i in range(25)]
        for pid in expected_ids:
            queue.push(_make_parcel(pid, priority=5, sla_deadline=shared_deadline))

        actual_ids = [queue.pop().parcel_id for _ in range(25)]
        assert actual_ids == expected_ids

    def test_top_k_at_risk_non_destructive_and_boundary_cases(self) -> None:
        queue = PrioritySlaQueue()
        t0 = datetime(2026, 12, 10, 8, 0, 0, tzinfo=UTC)

        p_low = _make_parcel("LOW", priority=1, sla_deadline=t0)
        p_med = _make_parcel("MED", priority=3, sla_deadline=t0 + timedelta(hours=2))
        p_high_late = _make_parcel("HIGH-LATE", priority=5, sla_deadline=t0 + timedelta(hours=4))
        p_high_early = _make_parcel("HIGH-EARLY", priority=5, sla_deadline=t0 + timedelta(hours=1))

        for parcel in [p_low, p_med, p_high_late, p_high_early]:
            queue.push(parcel)

        assert queue.top_k_at_risk(0) == []
        assert queue.top_k_at_risk(2) == [p_high_early, p_high_late]
        assert queue.top_k_at_risk(10) == [p_high_early, p_high_late, p_med, p_low]

        # Non-destructive check: size and pop order remain completely intact.
        assert len(queue) == 4
        assert [queue.pop() for _ in range(4)] == [p_high_early, p_high_late, p_med, p_low]

    @pytest.mark.parametrize("bad_k", [-1, -100, True, False])
    def test_top_k_at_risk_invalid_k_raises_value_error(self, bad_k: int) -> None:
        queue = PrioritySlaQueue()
        with pytest.raises(ValueError):
            queue.top_k_at_risk(bad_k)

    def test_clear_empties_queue_and_resets_for_reuse(self) -> None:
        queue = PrioritySlaQueue()
        for i in range(50):
            queue.push(_make_parcel(f"PCL-{i}", priority=(i % 5) + 1))

        assert len(queue) == 50
        queue.clear()
        assert len(queue) == 0
        assert queue.is_empty() is True

        with pytest.raises(EmptyStructureError):
            queue.pop()

        fresh = _make_parcel("FRESH", priority=2)
        queue.push(fresh)
        assert queue.peek() == fresh
        assert queue.pop() == fresh

    def test_randomized_500_parcel_ordering_invariant(self) -> None:
        rng = random.Random(20261209)
        queue = PrioritySlaQueue()
        base = datetime(2026, 12, 10, 0, 0, 0, tzinfo=UTC)

        expected_tuples: list[tuple[int, datetime, int, str]] = []
        for seq in range(500):
            priority = rng.randint(1, 5)
            deadline = base + timedelta(minutes=rng.randint(0, 120))
            parcel_id = f"RND-{seq:04d}"
            queue.push(_make_parcel(parcel_id, priority=priority, sla_deadline=deadline))
            expected_tuples.append((-priority, deadline, seq, parcel_id))

        expected_tuples.sort()
        expected_ids = [item[3] for item in expected_tuples]

        assert [p.parcel_id for p in queue.top_k_at_risk(15)] == expected_ids[:15]
        actual_ids = [queue.pop().parcel_id for _ in range(500)]
        assert actual_ids == expected_ids
