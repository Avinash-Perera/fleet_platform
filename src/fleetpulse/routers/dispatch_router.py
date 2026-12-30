"""Dispatch claim and zone pending-summary endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.routers.dependencies import (
    RequestUnitOfWork,
    enforce_api_rate_limit,
    get_current_user,
    get_dispatch_service,
    get_uow,
)
from fleetpulse.routers.errors import problem_responses
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    ParcelResponse,
    ZonePendingSummaryResponse,
)
from fleetpulse.services.dispatch_service import DispatchService

router = APIRouter(prefix="/api/v1/zones", tags=["dispatch"])


@router.post(
    "/{zone_id}/claim",
    response_model=ParcelResponse,
    responses={
        204: {"description": "No pending parcel available to claim."},
        **problem_responses(401, 403, 404, 409, 422, 429, 500),
    },
)
async def claim_next_parcel(
    zone_id: str,
    body: ClaimParcelRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    uow: Annotated[RequestUnitOfWork, Depends(get_uow)],
    _rl: Annotated[None, Depends(enforce_api_rate_limit)],
) -> ParcelResponse | Response:
    """Atomically claim the highest-priority pending parcel in `zone_id` (204 if empty)."""
    record = await service.claim_next_parcel(user, zone_id, body, uow.post_commit)
    if record is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return ParcelResponse.from_record(record)


@router.get(
    "/pending",
    response_model=list[ZonePendingSummaryResponse],
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(401, 403, 422, 429, 500),
)
async def list_pending_by_zone(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    limit_per_zone: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ZonePendingSummaryResponse]:
    """List authorized zones with up to `limit_per_zone` pending parcels (SQL window query)."""
    summaries = await service.list_zones_with_pending(user, limit_per_zone=limit_per_zone)
    return [ZonePendingSummaryResponse.from_domain(s) for s in summaries]


__all__ = ["router"]

