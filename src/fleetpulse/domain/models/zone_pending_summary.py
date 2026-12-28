"""ZonePendingSummary JOIN read model."""

from __future__ import annotations

from dataclasses import dataclass

from fleetpulse.domain.models.delivery_zone import DeliveryZone
from fleetpulse.domain.models.parcel import Parcel


@dataclass(frozen=True, slots=True)
class ZonePendingSummary:
    """A zone together with its pending (unassigned) parcels."""

    zone: DeliveryZone
    pending_parcels: tuple[Parcel, ...]


__all__ = ["ZonePendingSummary"]
