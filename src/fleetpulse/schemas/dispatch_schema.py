"""Dispatch API contracts and Redis Pub/Sub -> WebSocket event envelope."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from fleetpulse.domain.models.delivery_zone import DeliveryZone
from fleetpulse.domain.models.driver import Driver
from fleetpulse.domain.models.parcel import Parcel
from fleetpulse.domain.models.parcel_details import ParcelDetails
from fleetpulse.domain.models.parcel_record import ParcelRecord, ParcelStatus
from fleetpulse.domain.models.zone_pending_summary import ZonePendingSummary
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
    status: Literal["PENDING", "ASSIGNED", "CANCELLED"] = "PENDING"
    assigned_driver_id: NonBlankStr | None = None

    @classmethod
    def from_domain(
        cls,
        parcel: Parcel,
        *,
        status: ParcelStatus = "PENDING",
        assigned_driver_id: str | None = None,
    ) -> ParcelResponse:
        return cls(
            parcel_id=parcel.parcel_id,
            zone_id=parcel.zone_id,
            weight_kg=parcel.weight_kg,
            delivery_fee=parcel.delivery_fee,
            sla_deadline=parcel.sla_deadline,
            priority=parcel.priority,
            currency=parcel.currency,
            status=status,
            assigned_driver_id=assigned_driver_id,
        )

    @classmethod
    def from_record(cls, record: ParcelRecord) -> ParcelResponse:
        return cls.from_domain(
            record.parcel,
            status=record.status,
            assigned_driver_id=record.assigned_driver_id,
        )

    def to_parcel(self) -> Parcel:
        return Parcel(
            parcel_id=self.parcel_id,
            zone_id=self.zone_id,
            weight_kg=self.weight_kg,
            delivery_fee=self.delivery_fee,
            sla_deadline=self.sla_deadline,
            priority=self.priority,
            currency=self.currency,
        )

    def to_record(self) -> ParcelRecord:
        return ParcelRecord(
            parcel=self.to_parcel(),
            status=self.status,
            assigned_driver_id=self.assigned_driver_id,
        )


class DeliveryZoneResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    zone_id: NonBlankStr
    name: NonBlankStr
    region: NonBlankStr
    parent_zone_id: NonBlankStr | None = None
    sla_target_minutes: int = Field(gt=0)

    @classmethod
    def from_domain(cls, zone: DeliveryZone) -> DeliveryZoneResponse:
        return cls(
            zone_id=zone.zone_id,
            name=zone.name,
            region=zone.region,
            parent_zone_id=zone.parent_zone_id,
            sla_target_minutes=zone.sla_target_minutes,
        )


class DriverResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    driver_id: NonBlankStr
    name: NonBlankStr
    zone_id: NonBlankStr
    max_capacity_kg: PositiveWeightKg
    active: bool

    @classmethod
    def from_domain(cls, driver: Driver) -> DriverResponse:
        return cls(
            driver_id=driver.driver_id,
            name=driver.name,
            zone_id=driver.zone_id,
            max_capacity_kg=driver.max_capacity_kg,
            active=driver.active,
        )


class ParcelDetailsResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    parcel: ParcelResponse
    zone: DeliveryZoneResponse
    assigned_driver: DriverResponse | None = None
    status: Literal["PENDING", "ASSIGNED", "CANCELLED"]

    @classmethod
    def from_domain(cls, details: ParcelDetails) -> ParcelDetailsResponse:
        status: ParcelStatus = (
            "ASSIGNED"
            if details.status == "ASSIGNED"
            else "CANCELLED"
            if details.status == "CANCELLED"
            else "PENDING"
        )
        driver_id = details.assigned_driver.driver_id if details.assigned_driver else None
        return cls(
            parcel=ParcelResponse.from_domain(
                details.parcel, status=status, assigned_driver_id=driver_id
            ),
            zone=DeliveryZoneResponse.from_domain(details.zone),
            assigned_driver=(
                DriverResponse.from_domain(details.assigned_driver)
                if details.assigned_driver is not None
                else None
            ),
            status=status,
        )


class ZonePendingSummaryResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    zone: DeliveryZoneResponse
    pending_parcels: list[ParcelResponse]

    @classmethod
    def from_domain(cls, summary: ZonePendingSummary) -> ZonePendingSummaryResponse:
        return cls(
            zone=DeliveryZoneResponse.from_domain(summary.zone),
            pending_parcels=[
                ParcelResponse.from_domain(p, status="PENDING") for p in summary.pending_parcels
            ],
        )


class CursorPage[T](BaseModel):
    """Generic keyset pagination envelope."""

    model_config = RESPONSE_CONFIG

    items: list[T]
    next_cursor: str | None = None
    has_more: bool


class DispatchWsEvent(BaseModel):
    """Message relayed from Redis Pub/Sub to WebSocket clients."""

    model_config = RESPONSE_CONFIG

    event_id: NonBlankStr = Field(default_factory=lambda: uuid.uuid4().hex)
    schema_version: int = Field(default=1, ge=1)
    event_type: NonBlankStr
    zone_id: NonBlankStr
    parcel_id: NonBlankStr | None = None
    driver_id: NonBlankStr | None = None
    occurred_at: AwareDatetime
    payload: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "ClaimParcelRequest",
    "CreateParcelRequest",
    "CursorPage",
    "DeliveryZoneResponse",
    "DispatchWsEvent",
    "DriverResponse",
    "ParcelDetailsResponse",
    "ParcelResponse",
    "ZonePendingSummaryResponse",
]
