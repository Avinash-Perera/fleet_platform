"""Payload optimization API contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field

from fleetpulse.schemas._common import (
    REQUEST_CONFIG,
    RESPONSE_CONFIG,
    CurrencyCode,
    FeeDecimal,
    NonBlankStr,
    PositiveWeightKg,
)


class PayloadOptimizeRequest(BaseModel):
    model_config = REQUEST_CONFIG

    zone_id: NonBlankStr
    max_capacity_kg: PositiveWeightKg
    weight_scale: int = Field(default=10, gt=0, le=1000)


class PayloadOptimizeResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    selected_parcel_ids: list[str]
    total_revenue: FeeDecimal
    total_weight_kg: float = Field(ge=0, allow_inf_nan=False)
    currency: CurrencyCode = "LKR"


__all__ = ["PayloadOptimizeRequest", "PayloadOptimizeResponse"]
