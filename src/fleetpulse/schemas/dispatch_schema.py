"""Dispatch API contracts and Redis Pub/Sub -> WebSocket event envelope."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from fleetpulse.domain.models.parcel import Parcel
from fleetpulse.schemas._common import (
    REQUEST_CONFIG,
    RESPONSE_CONFIG,
    AwareDatetime,
    CurrencyCode,
    FeeDecimal,
    NonBlankStr,
    PositiveWeightKg,
    Priority,
)


class CreateParcelRequest(BaseModel):
    model_config = REQUEST_CONFIG

    parcel_id: NonBlankStr
    zone_id: NonBlankStr
    weight_kg: PositiveWeightKg
    delivery_fee: FeeDecimal
    sla_deadline: AwareDatetime
    priority: Priority = 1
    currency: CurrencyCode = "LKR"


class ClaimParcelRequest(BaseModel):
    model_config = REQUEST_CONFIG

    driver_id: NonBlankStr


class ParcelResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    parcel_id: NonBlankStr
    zone_id: NonBlankStr
    weight_kg: PositiveWeightKg
    delivery_fee: FeeDecimal
    sla_deadline: AwareDatetime
    priority: Priority
    currency: CurrencyCode

    @classmethod
    def from_domain(cls, parcel: Parcel) -> ParcelResponse:
        return cls(
            parcel_id=parcel.parcel_id,
            zone_id=parcel.zone_id,
            weight_kg=parcel.weight_kg,
            delivery_fee=parcel.delivery_fee,
            sla_deadline=parcel.sla_deadline,
            priority=parcel.priority,
            currency=parcel.currency,
        )


class DispatchWsEvent(BaseModel):
    """Message relayed from Redis Pub/Sub to WebSocket clients."""

    model_config = RESPONSE_CONFIG

    event_type: NonBlankStr
    zone_id: NonBlankStr
    parcel_id: NonBlankStr | None = None
    driver_id: NonBlankStr | None = None
    occurred_at: AwareDatetime
    payload: dict[str, Any] = Field(default_factory=dict)


__all__ = ["ClaimParcelRequest", "CreateParcelRequest", "DispatchWsEvent", "ParcelResponse"]
