"""Incident triage API contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from fleetpulse.schemas._common import REQUEST_CONFIG, RESPONSE_CONFIG, NonBlankStr


class IncidentSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class IncidentTriageRequest(BaseModel):
    model_config = REQUEST_CONFIG

    description: str = Field(min_length=1, max_length=8000)
    zone_id: NonBlankStr | None = None
    parcel_id: NonBlankStr | None = None
    reported_severity: IncidentSeverity | None = None


class TriageReportResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    severity: IncidentSeverity
    summary: NonBlankStr
    cited_sop_ids: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    used_fallback_rule: bool = False


__all__ = ["IncidentSeverity", "IncidentTriageRequest", "TriageReportResponse"]
