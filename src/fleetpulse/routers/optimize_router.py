"""Bounded CPU-offloaded payload optimization endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.routers.dependencies import (
    enforce_api_rate_limit,
    get_current_user,
    get_optimization_service,
)
from fleetpulse.routers.errors import problem_responses
from fleetpulse.schemas.optimize_schema import PayloadOptimizeRequest, PayloadOptimizeResponse
from fleetpulse.services.optimization_service import OptimizationService

router = APIRouter(prefix="/api/v1/optimize", tags=["optimize"])


@router.post(
    "/payload",
    response_model=PayloadOptimizeResponse,
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(401, 403, 422, 429, 500, 504),
)
async def optimize_payload(
    body: PayloadOptimizeRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[OptimizationService, Depends(get_optimization_service)],
) -> PayloadOptimizeResponse:
    """Compute optimal 0/1 Knapsack truck payload for pending parcels in `body.zone_id`."""
    return await service.optimize_zone_payload(user, body)


__all__ = ["router"]

