"""Adversarial red-team pytest suite for `PayloadKnapsackOptimizer` and `PayloadPlan`.

Covers empty inputs, zero-capacity and all-overweight boundaries, classic greedy-trap
counterexamples, exact `Decimal` precision, safe float weight discretization, 0/1 single-use
invariants, and cross-validation across top-down, 1D bottom-up, and 2D backtracking solvers.
"""

from __future__ import annotations

import math
import random
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from fleetpulse.domain.models.parcel import Parcel
from fleetpulse.dsa_core import PayloadKnapsackOptimizer, PayloadPlan


def _make_parcel(parcel_id: str, weight_kg: float, fee: str) -> Parcel:
    return Parcel(
        parcel_id=parcel_id,
        zone_id="LK-CMB-01",
        weight_kg=weight_kg,
        delivery_fee=Decimal(fee),
        sla_deadline=datetime(2026, 12, 21, 18, 0, 0, tzinfo=UTC),
        priority=3,
    )


class TestValidationAndImmutability:
    """Validation and immutability tests for `PayloadPlan` and `PayloadKnapsackOptimizer`."""

    def test_payload_plan_is_frozen_and_slotted(self) -> None:
        plan = PayloadPlan(
            selected_parcels=(),
            total_revenue=Decimal("0"),
            total_weight_kg=0.0,
        )
        assert not hasattr(plan, "__dict__")
        with pytest.raises(FrozenInstanceError):
            plan.total_weight_kg = 5.0  # type: ignore[misc]

    def test_payload_plan_invalid_values_raise(self) -> None:
        with pytest.raises(ValueError):
            PayloadPlan((), Decimal("-0.01"), 0.0)
        with pytest.raises(ValueError):
            PayloadPlan((), Decimal("NaN"), 0.0)
        with pytest.raises(ValueError):
            PayloadPlan((), Decimal("0"), -1.0)
        with pytest.raises(ValueError):
            PayloadPlan((), Decimal("0"), math.inf)
        with pytest.raises(ValueError):
            PayloadPlan((), Decimal("0"), True)

    @pytest.mark.parametrize("bad_scale", [0, -10, True, False])
    def test_invalid_weight_scale_raises(self, bad_scale: int) -> None:
        with pytest.raises(ValueError):
            PayloadKnapsackOptimizer(weight_scale=bad_scale)

    @pytest.mark.parametrize("bad_cap", [-0.1, -100.0, math.nan, math.inf, -math.inf, True, False])
    def test_invalid_max_capacity_raises_across_all_methods(self, bad_cap: float) -> None:
        opt = PayloadKnapsackOptimizer()
        parcels = [_make_parcel("P1", 1.0, "100.00")]

        with pytest.raises(ValueError):
            opt.max_revenue_top_down(parcels, bad_cap)
        with pytest.raises(ValueError):
            opt.max_revenue_bottom_up(parcels, bad_cap)
        with pytest.raises(ValueError):
            opt.optimize_load(parcels, bad_cap)


class TestPayloadKnapsackOptimizer:
    """Red-team algorithmic tests for `PayloadKnapsackOptimizer`."""

    def test_empty_parcels_and_zero_capacity_and_all_overweight(self) -> None:
        opt = PayloadKnapsackOptimizer()
        heavy = [_make_parcel("H1", 12.0, "900.00"), _make_parcel("H2", 8.5, "700.00")]

        # Empty parcel list
        assert opt.max_revenue_top_down([], 10.0) == Decimal("0")
        assert opt.max_revenue_bottom_up([], 10.0) == Decimal("0")
        empty_plan = opt.optimize_load([], 10.0)
        assert empty_plan == PayloadPlan((), Decimal("0"), 0.0)

        # Zero-capacity truck
        assert opt.max_revenue_top_down(heavy, 0.0) == Decimal("0")
        assert opt.max_revenue_bottom_up(heavy, 0.0) == Decimal("0")
        zero_plan = opt.optimize_load(heavy, 0.0)
        assert zero_plan == PayloadPlan((), Decimal("0"), 0.0)

        # All parcels overweight
        assert opt.max_revenue_top_down(heavy, 8.4) == Decimal("0")
        assert opt.max_revenue_bottom_up(heavy, 8.4) == Decimal("0")
        overweight_plan = opt.optimize_load(heavy, 8.4)
        assert overweight_plan == PayloadPlan((), Decimal("0"), 0.0)

    def test_greedy_trap_finds_true_dp_optimum(self) -> None:
        """Greedy value-per-kg picks A (100/kg => 600), but DP picks B + C (800)."""
        opt = PayloadKnapsackOptimizer(weight_scale=10)
        p_a = _make_parcel("TRAP-A", 6.0, "600.00")  # 100.00 LKR/kg
        p_b = _make_parcel("OPT-B", 5.0, "400.00")  # 80.00 LKR/kg
        p_c = _make_parcel("OPT-C", 5.0, "400.00")  # 80.00 LKR/kg
        parcels = [p_a, p_b, p_c]

        top_down = opt.max_revenue_top_down(parcels, 10.0)
        bottom_up = opt.max_revenue_bottom_up(parcels, 10.0)
        plan = opt.optimize_load(parcels, 10.0)

        assert top_down == Decimal("800.00")
        assert bottom_up == Decimal("800.00")
        assert plan.total_revenue == Decimal("800.00")
        assert plan.selected_parcels == (p_b, p_c)
        assert plan.total_weight_kg == 10.0

    def test_zero_one_constraint_never_reuses_single_parcel(self) -> None:
        """Guards against iterating 1D bottom-up capacity forwards (unbounded knapsack bug)."""
        opt = PayloadKnapsackOptimizer(weight_scale=10)
        only_parcel = [_make_parcel("SINGLE", 2.0, "500.00")]

        assert opt.max_revenue_top_down(only_parcel, 10.0) == Decimal("500.00")
        assert opt.max_revenue_bottom_up(only_parcel, 10.0) == Decimal("500.00")
        plan = opt.optimize_load(only_parcel, 10.0)
        assert plan.selected_parcels == tuple(only_parcel)
        assert plan.total_revenue == Decimal("500.00")
        assert plan.total_weight_kg == 2.0

    def test_exact_decimal_precision_and_float_weight_boundary(self) -> None:
        """Verify 0.1 + 0.2 == 0.3 fits in 0.3 kg and Decimal fees never lose cent precision."""
        opt = PayloadKnapsackOptimizer(weight_scale=10)
        p1 = _make_parcel("P1", 0.1, "199.99")
        p2 = _make_parcel("P2", 0.2, "300.01")
        p3 = _make_parcel("P3", 0.3, "499.99")
        parcels = [p1, p2, p3]

        expected_revenue = Decimal("500.00")
        assert opt.max_revenue_top_down(parcels, 0.3) == expected_revenue
        assert opt.max_revenue_bottom_up(parcels, 0.3) == expected_revenue

        plan = opt.optimize_load(parcels, 0.3)
        assert plan.selected_parcels == (p1, p2)
        assert plan.total_revenue == expected_revenue
        assert plan.total_weight_kg == 0.3
        assert plan.total_weight_kg <= 0.3

    def test_conservative_discretization_never_exceeds_capacity(self) -> None:
        """Non-multiple weights ceil up and capacity floors down so truck is never overloaded."""
        opt = PayloadKnapsackOptimizer(weight_scale=10)
        # Two 1.14 kg parcels weigh 2.28 kg total, which exceeds a 2.24 kg capacity.
        parcels = [
            _make_parcel("A", 1.14, "500.00"),
            _make_parcel("B", 1.14, "500.00"),
        ]
        plan = opt.optimize_load(parcels, 2.24)
        assert len(plan.selected_parcels) == 1
        assert plan.total_weight_kg <= 2.24

        # With finer 10g resolution (weight_scale=100), exact 2.28 kg fits in 2.28 kg.
        fine_opt = PayloadKnapsackOptimizer(weight_scale=100)
        assert fine_opt.weight_scale == 100
        fine_plan = fine_opt.optimize_load(parcels, 2.28)
        assert len(fine_plan.selected_parcels) == 2
        assert fine_plan.total_revenue == Decimal("1000.00")
        assert fine_plan.total_weight_kg == 2.28

    def test_zero_fee_parcel_is_not_needlessly_loaded(self) -> None:
        opt = PayloadKnapsackOptimizer()
        p_free = _make_parcel("FREE", 2.0, "0.00")
        p_paid = _make_parcel("PAID", 3.0, "250.50")

        plan = opt.optimize_load([p_free, p_paid], 5.0)
        assert plan.selected_parcels == (p_paid,)
        assert plan.total_revenue == Decimal("250.50")
        assert plan.total_weight_kg == 3.0

    def test_randomized_equivalence_across_all_three_solvers(self) -> None:
        """All 3 DP solvers must agree identically across 30 randomized dispatch scenarios."""
        rng = random.Random(20261221)
        opt = PayloadKnapsackOptimizer(weight_scale=10)

        for trial in range(30):
            count = rng.randint(1, 18)
            parcels = [
                _make_parcel(
                    f"T{trial}-P{i}",
                    weight_kg=rng.randint(1, 45) / 10.0,
                    fee=f"{rng.randint(50, 2500)}.{rng.randint(0, 99):02d}",
                )
                for i in range(count)
            ]
            max_cap = rng.randint(5, 120) / 10.0

            rev_top = opt.max_revenue_top_down(parcels, max_cap)
            rev_bottom = opt.max_revenue_bottom_up(parcels, max_cap)
            plan = opt.optimize_load(parcels, max_cap)

            assert rev_top == rev_bottom == plan.total_revenue
            assert plan.total_weight_kg <= max_cap
            assert len(set(plan.selected_parcels)) == len(plan.selected_parcels)
            assert sum((p.delivery_fee for p in plan.selected_parcels), Decimal("0")) == rev_top
