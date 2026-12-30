"""Pydantic v2 API contracts (DTOs) layer — Milestone 1B."""

from __future__ import annotations

from fleetpulse.schemas.auth_schema import (
    LoginRequest,
    TokenResponse,
    UserPrincipalResponse,
    WsTicketResponse,
)
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    CreateParcelRequest,
    CursorPage,
    DeliveryZoneResponse,
    DispatchWsEvent,
    DriverResponse,
    ParcelDetailsResponse,
    ParcelResponse,
    ZonePendingSummaryResponse,
)
from fleetpulse.schemas.optimize_schema import PayloadOptimizeRequest, PayloadOptimizeResponse
from fleetpulse.schemas.problem_schema import ProblemDetails
from fleetpulse.schemas.triage_schema import (
    IncidentSeverity,
    IncidentTriageRequest,
    TriageReportResponse,
)

__all__ = [
    "ClaimParcelRequest",
    "CreateParcelRequest",
    "CursorPage",
    "DeliveryZoneResponse",
    "DispatchWsEvent",
    "DriverResponse",
    "IncidentSeverity",
    "IncidentTriageRequest",
    "LoginRequest",
    "ParcelDetailsResponse",
    "ParcelResponse",
    "PayloadOptimizeRequest",
    "PayloadOptimizeResponse",
    "ProblemDetails",
    "TokenResponse",
    "TriageReportResponse",
    "UserPrincipalResponse",
    "WsTicketResponse",
    "ZonePendingSummaryResponse",
]
