"""Dispatch claim and zone pending-summary endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse

from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.routers.dependencies import (
    RequestUnitOfWork,
    enforce_api_rate_limit,
    get_current_user,
    get_dispatch_service,
    get_idempotency_service,
    get_uow,
)
from fleetpulse.routers.errors import problem_responses
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    ParcelResponse,
    ZonePendingSummaryResponse,
)
from fleetpulse.services.dispatch_service import DispatchService
from fleetpulse.services.idempotency_service import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    IdempotencyDecision,
    IdempotencyService,
)

router = APIRouter(prefix="/api/v1/zones", tags=["dispatch"])


@router.post(
    "/{zone_id}/claim",
    response_model=ParcelResponse,
    responses={
        204: {"description": "No pending parcel available to claim."},
        **problem_responses(400, 401, 403, 404, 409, 413, 422, 429, 500),
    },
)
async def claim_next_parcel(
    zone_id: str,
    body: ClaimParcelRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    uow: Annotated[RequestUnitOfWork, Depends(get_uow)],
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    _rl: Annotated[None, Depends(enforce_api_rate_limit)],
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)] = None,
) -> ParcelResponse | Response:
    """Atomically claim the next pending parcel in `zone_id`; supports `Idempotency-Key`."""
    decision: IdempotencyDecision | None = None
    if idempotency_key is not None:
        decision = await idempotency.begin(
            user_id=user.user_id,
            method="POST",
            path=request.url.path,
            idem_key=idempotency_key,
            payload=body.model_dump(mode="json"),
        )
        if decision.replayed:
            replay_status = decision.status_code or status.HTTP_200_OK
            if replay_status == status.HTTP_204_NO_CONTENT:
                return Response(
                    status_code=status.HTTP_204_NO_CONTENT,
                    headers={IDEMPOTENT_REPLAYED_HEADER: "true"},
                )
            return JSONResponse(
                status_code=replay_status,
                content=decision.response_body,
                headers={IDEMPOTENT_REPLAYED_HEADER: "true"},
            )

        captured_decision = decision

        async def _abort_idem() -> None:
            await idempotency.abort(captured_decision.cache_key)

        uow.on_rollback.add(_abort_idem)

    record = await service.claim_next_parcel(user, zone_id, body, uow.post_commit)
    if record is None:
        if decision is not None:
            captured_empty = decision

            async def _complete_empty() -> None:
                await idempotency.complete(
                    cache_key=captured_empty.cache_key,
                    request_sha256=captured_empty.request_sha256,
                    status_code=status.HTTP_204_NO_CONTENT,
                    response_body=None,
                )

            uow.post_commit.add(_complete_empty)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    response_dto = ParcelResponse.from_record(record)
    if decision is not None:
        response_json = response_dto.model_dump(mode="json")
        captured = decision

        async def _complete_claimed() -> None:
            await idempotency.complete(
                cache_key=captured.cache_key,
                request_sha256=captured.request_sha256,
                status_code=status.HTTP_200_OK,
                response_body=response_json,
            )

        uow.post_commit.add(_complete_claimed)
    return response_dto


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
