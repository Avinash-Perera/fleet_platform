"""Parcel creation, reads (404-hiding), details JOIN, and keyset pagination routes."""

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
    CreateParcelRequest,
    CursorPage,
    ParcelDetailsResponse,
    ParcelResponse,
)
from fleetpulse.services.dispatch_service import DispatchService
from fleetpulse.services.idempotency_service import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    IdempotencyDecision,
    IdempotencyService,
)

router = APIRouter(prefix="/api/v1", tags=["parcels"])


@router.post(
    "/parcels",
    response_model=ParcelResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(400, 401, 403, 404, 409, 413, 422, 429, 500),
)
async def create_parcel(
    body: CreateParcelRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    uow: Annotated[RequestUnitOfWork, Depends(get_uow)],
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)] = None,
) -> ParcelResponse | Response:
    """Create a new `PENDING` parcel; supports optional `Idempotency-Key` replay."""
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
            return JSONResponse(
                status_code=decision.status_code or status.HTTP_201_CREATED,
                content=decision.response_body,
                headers={IDEMPOTENT_REPLAYED_HEADER: "true"},
            )

        captured_decision = decision

        async def _abort_idem() -> None:
            await idempotency.abort(captured_decision.cache_key)

        uow.on_rollback.add(_abort_idem)

    record = await service.create_parcel(user, body, uow.post_commit)
    response_dto = ParcelResponse.from_record(record)
    if decision is not None:
        response_json = response_dto.model_dump(mode="json")
        captured = decision

        async def _complete_idem() -> None:
            await idempotency.complete(
                cache_key=captured.cache_key,
                request_sha256=captured.request_sha256,
                status_code=status.HTTP_201_CREATED,
                response_body=response_json,
            )

        uow.post_commit.add(_complete_idem)
    return response_dto


@router.get(
    "/parcels/{parcel_id}",
    response_model=ParcelResponse,
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(401, 404, 429, 500),
)
async def get_parcel(
    parcel_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
) -> ParcelResponse:
    """Fetch a parcel by ID (missing and cross-zone unauthorized reads both return 404)."""
    record = await service.get_parcel(user, parcel_id)
    return ParcelResponse.from_record(record)


@router.get(
    "/parcels/{parcel_id}/details",
    response_model=ParcelDetailsResponse,
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(401, 404, 429, 500),
)
async def get_parcel_details(
    parcel_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
) -> ParcelDetailsResponse:
    """Fetch parcel joined with zone and assigned driver (missing and unauthorized return 404)."""
    details = await service.get_parcel_details(user, parcel_id)
    return ParcelDetailsResponse.from_domain(details)


@router.get(
    "/zones/{zone_id}/parcels",
    response_model=CursorPage[ParcelResponse],
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(400, 401, 403, 422, 429, 500),
)
async def list_zone_pending_parcels(
    zone_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> CursorPage[ParcelResponse]:
    """Keyset-paginated list of pending parcels ordered by `(priority DESC, sla ASC, id ASC)`."""
    page = await service.list_pending_page(user, zone_id, limit=limit, cursor=cursor)
    return CursorPage[ParcelResponse](
        items=[ParcelResponse.from_domain(p, status="PENDING") for p in page.items],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


__all__ = ["router"]
