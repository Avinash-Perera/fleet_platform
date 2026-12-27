"""Pydantic v2 API contracts (DTOs) layer — Milestone 1B."""

from __future__ import annotations

from fleetpulse.schemas.auth_schema import LoginRequest, TokenResponse, UserPrincipalResponse
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    CreateParcelRequest,
    DispatchWsEvent,
    ParcelResponse,
)
from fleetpulse.schemas.optimize_schema import PayloadOptimizeRequest, PayloadOptimizeResponse
from fleetpulse.schemas.triage_schema import (
    IncidentSeverity,
    IncidentTriageRequest,
    TriageReportResponse,
)

__all__ = [
    "ClaimParcelRequest",
    "CreateParcelRequest",
    "DispatchWsEvent",
    "IncidentSeverity",
    "IncidentTriageRequest",
    "LoginRequest",
    "ParcelResponse",
    "PayloadOptimizeRequest",
    "PayloadOptimizeResponse",
    "TokenResponse",
    "TriageReportResponse",
    "UserPrincipalResponse",
]
