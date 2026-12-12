"""Parcel domain entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from fleetpulse.domain.models._validators import (
    require_finite,
    require_non_empty,
    require_tz_aware,
)


@dataclass(frozen=True, slots=True)
class Parcel:
    """A last-mile shipment awaiting or undergoing dispatch."""

    parcel_id: str
    zone_id: str
    weight_kg: float
    delivery_fee: Decimal
    sla_deadline: datetime
    priority: int = 1
    currency: str = "LKR"

    def __post_init__(self) -> None:
        require_non_empty(self.parcel_id, "parcel_id")
        require_non_empty(self.zone_id, "zone_id")
        require_finite(self.weight_kg, "weight_kg")
        if self.weight_kg <= 0.0:
            raise ValueError("weight_kg must be strictly positive.")
        if not self.delivery_fee.is_finite() or self.delivery_fee < Decimal("0"):
            raise ValueError("delivery_fee must be a finite, non-negative Decimal.")
        require_tz_aware(self.sla_deadline, "sla_deadline")
        if not 1 <= self.priority <= 5:
            raise ValueError("priority must be between 1 and 5 inclusive.")
        if len(self.currency) != 3 or not self.currency.isalpha() or not self.currency.isupper():
            raise ValueError("currency must be a 3-letter uppercase ISO 4217 code (e.g. 'LKR').")


__all__ = ["Parcel"]
