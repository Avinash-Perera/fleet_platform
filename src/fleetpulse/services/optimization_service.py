"""Payload optimization: async I/O on the loop, bounded CPU-bound knapsack off the loop."""

from __future__ import annotations

import asyncio
from concurrent.futures import Executor

from fleetpulse.domain.interfaces import DispatchRepository
from fleetpulse.domain.models import AuthenticatedUser, Parcel
from fleetpulse.dsa_core.payload_knapsack import PayloadKnapsackOptimizer, PayloadPlan
from fleetpulse.exceptions import OptimizationTimeoutError
from fleetpulse.schemas.optimize_schema import PayloadOptimizeRequest, PayloadOptimizeResponse
from fleetpulse.services.auth_policy import AuthorizationPolicy


class OptimizationLimitError(ValueError):
    """Raised when an optimization request violates capacity, parcel count, or currency caps."""


def _run_knapsack(
    weight_scale: int,
    parcels: tuple[Parcel, ...],
    max_capacity_kg: float,
) -> PayloadPlan:
    """Module-level worker function picklable for `ProcessPoolExecutor` (`spawn`)."""
    optimizer = PayloadKnapsackOptimizer(weight_scale=weight_scale)
    return optimizer.optimize_load(parcels, max_capacity_kg)


class OptimizationService:
    """Runs exact 0/1 Knapsack optimization with strict DoS caps, concurrency, and timeout."""

    def __init__(
        self,
        repo: DispatchRepository,
        policy: AuthorizationPolicy,
        executor: Executor | None = None,
        *,
        max_capacity_kg: float = 5000.0,
        max_parcels: int = 500,
        max_concurrency: int = 2,
        timeout_seconds: float = 10.0,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self._repo = repo
        self._policy = policy
        self._executor = executor
        self._max_capacity_kg = max_capacity_kg
        self._max_parcels = max_parcels
        self._timeout_seconds = timeout_seconds
        self._semaphore = semaphore or asyncio.Semaphore(max_concurrency)

    async def optimize_zone_payload(
        self, actor: AuthenticatedUser, request: PayloadOptimizeRequest
    ) -> PayloadOptimizeResponse:
        self._policy.authorize_optimize(actor, request.zone_id)
        if request.max_capacity_kg > self._max_capacity_kg:
            raise OptimizationLimitError(
                f"max_capacity_kg exceeds maximum allowed ({self._max_capacity_kg})."
            )

        parcels = tuple(
            await self._repo.list_pending_parcels(request.zone_id, limit=self._max_parcels + 1)
        )
        if len(parcels) > self._max_parcels:
            raise OptimizationLimitError(
                f"Zone pending parcel count exceeds maximum allowed ({self._max_parcels})."
            )

        currencies = {p.currency for p in parcels}
        if len(currencies) > 1:
            raise OptimizationLimitError(
                f"Mixed currencies in zone '{request.zone_id}' cannot be summed: "
                f"{sorted(currencies)}."
            )

        async with self._semaphore:
            try:
                if self._executor is not None:
                    loop = asyncio.get_running_loop()
                    plan = await asyncio.wait_for(
                        loop.run_in_executor(
                            self._executor,
                            _run_knapsack,
                            request.weight_scale,
                            parcels,
                            request.max_capacity_kg,
                        ),
                        timeout=self._timeout_seconds,
                    )
                else:
                    plan = await asyncio.wait_for(
                        asyncio.to_thread(
                            _run_knapsack,
                            request.weight_scale,
                            parcels,
                            request.max_capacity_kg,
                        ),
                        timeout=self._timeout_seconds,
                    )
            except TimeoutError as exc:
                raise OptimizationTimeoutError("Payload optimization timed out.") from exc

        currency = parcels[0].currency if parcels else "LKR"
        return PayloadOptimizeResponse(
            selected_parcel_ids=[p.parcel_id for p in plan.selected_parcels],
            total_revenue=plan.total_revenue,
            total_weight_kg=plan.total_weight_kg,
            currency=currency,
        )


__all__ = ["OptimizationLimitError", "OptimizationService"]
