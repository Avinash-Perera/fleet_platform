"""0/1 Knapsack payload optimizer with exact Decimal revenue and safe weight discretization.

Milestone 1A — Day 4 (Dynamic Programming: Top-Down Memoization, 1D & 2D Bottom-Up).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from fleetpulse.domain.models.parcel import Parcel

_ZERO_DECIMAL = Decimal("0")


@dataclass(frozen=True, slots=True)
class PayloadPlan:
    """Immutable optimal truck-loading plan produced by `PayloadKnapsackOptimizer`."""

    selected_parcels: tuple[Parcel, ...]
    total_revenue: Decimal
    total_weight_kg: float

    def __post_init__(self) -> None:
        if not self.total_revenue.is_finite() or self.total_revenue < _ZERO_DECIMAL:
            raise ValueError("total_revenue must be a finite, non-negative Decimal.")
        if (
            isinstance(self.total_weight_kg, bool)
            or not math.isfinite(self.total_weight_kg)
            or self.total_weight_kg < 0.0
        ):
            raise ValueError("total_weight_kg must be a finite, non-negative float.")


class PayloadKnapsackOptimizer:
    """Exact 0/1 Knapsack optimizer maximizing `Parcel.delivery_fee` within truck capacity.

    Discretizes continuous kilogram weights into integer units scaled by `weight_scale`
    (default `10`, i.e., 100g units) using `Decimal` arithmetic:
        - `max_capacity_kg` is floored (`ROUND_FLOOR`) so capacity is never overestimated.
        - Parcel `weight_kg` values are ceiled (`ROUND_CEILING`) so selected weight never
          exceeds `max_capacity_kg` due to floating-point rounding drift.
    """

    _weight_scale: int

    def __init__(self, weight_scale: int = 10) -> None:
        """Initialize the optimizer with integer discretization scale `weight_scale`."""
        if isinstance(weight_scale, bool) or weight_scale <= 0:
            raise ValueError("weight_scale must be a positive integer.")
        self._weight_scale = weight_scale

    @property
    def weight_scale(self) -> int:
        """Return the integer units-per-kilogram discretization factor."""
        return self._weight_scale

    def _discretize_capacity(self, max_capacity_kg: float) -> int:
        if (
            isinstance(max_capacity_kg, bool)
            or not math.isfinite(max_capacity_kg)
            or max_capacity_kg < 0.0
        ):
            raise ValueError("max_capacity_kg must be a finite, non-negative number.")
        scaled = Decimal(str(max_capacity_kg)) * self._weight_scale
        return int(scaled.to_integral_value(rounding=ROUND_FLOOR))

    def _discretize_weight(self, weight_kg: float) -> int:
        scaled = Decimal(str(weight_kg)) * self._weight_scale
        return int(scaled.to_integral_value(rounding=ROUND_CEILING))

    def max_revenue_top_down(
        self,
        parcels: Sequence[Parcel],
        max_capacity_kg: float,
    ) -> Decimal:
        """Compute maximum achievable revenue via top-down 0/1 Knapsack with `@functools.cache`.

        Time Complexity: O(n * W) where W = floor(max_capacity_kg * weight_scale).
        Space Complexity: O(n * W) memo table + O(n) recursion stack.
        """
        cap_units = self._discretize_capacity(max_capacity_kg)
        if not parcels or cap_units == 0:
            return _ZERO_DECIMAL

        items: tuple[tuple[int, Decimal], ...] = tuple(
            (self._discretize_weight(parcel.weight_kg), parcel.delivery_fee) for parcel in parcels
        )
        n = len(items)

        @functools.cache
        def solve(idx: int, remaining: int) -> Decimal:
            if idx == n or remaining == 0:
                return _ZERO_DECIMAL

            skip = solve(idx + 1, remaining)
            weight_units, fee = items[idx]
            if weight_units <= remaining:
                take = fee + solve(idx + 1, remaining - weight_units)
                if take > skip:
                    return take
            return skip

        return solve(0, cap_units)

    def max_revenue_bottom_up(
        self,
        parcels: Sequence[Parcel],
        max_capacity_kg: float,
    ) -> Decimal:
        """Compute maximum achievable revenue via 1D space-optimized bottom-up DP.

        Iterates capacity backwards from `cap_units` down to `weight_units` so each parcel
        is considered at most once (0/1 constraint).

        Time Complexity: O(n * W).
        Space Complexity: O(W).
        """
        cap_units = self._discretize_capacity(max_capacity_kg)
        if not parcels or cap_units == 0:
            return _ZERO_DECIMAL

        dp: list[Decimal] = [_ZERO_DECIMAL] * (cap_units + 1)

        for parcel in parcels:
            weight_units = self._discretize_weight(parcel.weight_kg)
            if weight_units > cap_units:
                continue
            fee = parcel.delivery_fee
            for cap in range(cap_units, weight_units - 1, -1):
                candidate = dp[cap - weight_units] + fee
                if candidate > dp[cap]:
                    dp[cap] = candidate

        return dp[cap_units]

    def optimize_load(
        self,
        parcels: Sequence[Parcel],
        max_capacity_kg: float,
    ) -> PayloadPlan:
        """Compute the exact optimal `PayloadPlan` via 2D bottom-up DP with backtracking.

        Time Complexity: O(n * W).
        Space Complexity: O(n * W).
        """
        cap_units = self._discretize_capacity(max_capacity_kg)
        if not parcels or cap_units == 0:
            return PayloadPlan(
                selected_parcels=(),
                total_revenue=_ZERO_DECIMAL,
                total_weight_kg=0.0,
            )

        n = len(parcels)
        weights = [self._discretize_weight(parcel.weight_kg) for parcel in parcels]
        fees = [parcel.delivery_fee for parcel in parcels]

        dp: list[list[Decimal]] = [[_ZERO_DECIMAL] * (cap_units + 1) for _ in range(n + 1)]

        for i in range(1, n + 1):
            w = weights[i - 1]
            fee = fees[i - 1]
            prev_row = dp[i - 1]
            curr_row = dp[i]

            for cap in range(cap_units + 1):
                best = prev_row[cap]
                if w <= cap:
                    take = prev_row[cap - w] + fee
                    if take > best:
                        best = take
                curr_row[cap] = best

        selected: list[Parcel] = []
        cap = cap_units
        for i in range(n, 0, -1):
            if dp[i][cap] != dp[i - 1][cap]:
                selected.append(parcels[i - 1])
                cap -= weights[i - 1]
                if cap == 0:
                    break

        selected.reverse()
        total_revenue = sum((parcel.delivery_fee for parcel in selected), _ZERO_DECIMAL)
        total_weight_dec = sum(
            (Decimal(str(parcel.weight_kg)) for parcel in selected),
            _ZERO_DECIMAL,
        )

        return PayloadPlan(
            selected_parcels=tuple(selected),
            total_revenue=total_revenue,
            total_weight_kg=float(total_weight_dec),
        )


__all__ = ["PayloadKnapsackOptimizer", "PayloadPlan"]
