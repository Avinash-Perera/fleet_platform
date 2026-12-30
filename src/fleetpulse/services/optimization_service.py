"""Payload optimization: async I/O on the loop, CPU-bound knapsack off the loop."""

from __future__ import annotations

import asyncio
from concurrent.futures import Executor

from fleetpulse.domain.interfaces import DispatchRepository
from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.dsa_core.payload_knapsack import PayloadKnapsackOptimizer, PayloadPlan
from fleetpulse.schemas.optimize_schema import PayloadOptimizeRequest, PayloadOptimizeResponse
from fleetpulse.services.auth_policy import AuthorizationPolicy


class OptimizationService:
    def __init__(
        self,
        repo: DispatchRepository,
        policy: AuthorizationPolicy,
        executor: Executor | None = None,
    ) -> None:
        self._repo = repo
        self._policy = policy
        self._executor = executor

    async def optimize_zone_payload(
        self, actor: AuthenticatedUser, request: PayloadOptimizeRequest
    ) -> PayloadOptimizeResponse:
        self._policy.authorize_optimize(actor, request.zone_id)
        parcels = await self._repo.list_pending_parcels(request.zone_id)
        optimizer = PayloadKnapsackOptimizer(weight_scale=request.weight_scale)
        plan: PayloadPlan
        if self._executor is not None:
            loop = asyncio.get_running_loop()
            plan = await loop.run_in_executor(
                self._executor, optimizer.optimize_load, parcels, request.max_capacity_kg
            )
        else:
            plan = await asyncio.to_thread(
                optimizer.optimize_load, parcels, request.max_capacity_kg
            )
        currency = parcels[0].currency if parcels else "LKR"
        return PayloadOptimizeResponse(
            selected_parcel_ids=[p.parcel_id for p in plan.selected_parcels],
            total_revenue=plan.total_revenue,
            total_weight_kg=plan.total_weight_kg,
            currency=currency,
        )


__all__ = ["OptimizationService"]
