"""Deterministic incident-triage endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.routers.dependencies import (
    enforce_api_rate_limit,
    enforce_triage_rate_limit,
    get_current_user,
    get_policy,
    get_triage_engine,
)
from fleetpulse.routers.errors import problem_responses
from fleetpulse.schemas.triage_schema import IncidentTriageRequest, TriageReportResponse
from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.triage_rules import TriageRuleEngine

router = APIRouter(prefix="/api/v1/triage", tags=["triage"])


@router.post(
    "/incident",
    response_model=TriageReportResponse,
    dependencies=[Depends(enforce_api_rate_limit), Depends(enforce_triage_rate_limit)],
    responses=problem_responses(401, 403, 422, 429, 500),
)
async def triage_incident(
    body: IncidentTriageRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    policy: Annotated[AuthorizationPolicy, Depends(get_policy)],
    engine: Annotated[TriageRuleEngine, Depends(get_triage_engine)],
) -> TriageReportResponse:
    """Evaluate an incident against the deterministic SOP rule chain."""
    policy.authorize_triage(user, body.zone_id)
    return await engine.evaluate(body)


__all__ = ["router"]

