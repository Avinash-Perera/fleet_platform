"""RFC 7807 Problem Details API error contract."""

from __future__ import annotations

from pydantic import BaseModel, Field

from fleetpulse.schemas._common import RESPONSE_CONFIG, NonBlankStr


class ProblemDetails(BaseModel):
    """RFC 7807 `application/problem+json` response body."""

    model_config = RESPONSE_CONFIG

    type: str = "about:blank"
    title: NonBlankStr
    status: int = Field(ge=400, le=599)
    detail: str
    trace_id: NonBlankStr


__all__ = ["ProblemDetails"]

