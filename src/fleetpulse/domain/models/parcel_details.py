"""ParcelDetails JOIN read model."""

from __future__ import annotations

from dataclasses import dataclass

from fleetpulse.domain.models.delivery_zone import DeliveryZone
from fleetpulse.domain.models.driver import Driver
from fleetpulse.domain.models.parcel import Parcel


@dataclass(frozen=True, slots=True)
class ParcelDetails:
    """Parcel joined with its zone and (optional) assigned driver in one query."""

    parcel: Parcel
    zone: DeliveryZone
    assigned_driver: Driver | None
    status: str


__all__ = ["ParcelDetails"]
