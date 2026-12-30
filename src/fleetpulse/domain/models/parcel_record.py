"""ParcelRecord read model preserving status and driver assignment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fleetpulse.domain.models._validators import require_non_empty
from fleetpulse.domain.models.parcel import Parcel

ParcelStatus = Literal["PENDING", "ASSIGNED", "CANCELLED"]
_VALID_STATUSES = frozenset({"PENDING", "ASSIGNED", "CANCELLED"})


@dataclass(frozen=True, slots=True)
class ParcelRecord:
    """Immutable persistence view of a parcel including dispatch state."""

    parcel: Parcel
    status: ParcelStatus = "PENDING"
    assigned_driver_id: str | None = None

    def __post_init__(self) -> None:
        if self.status not in _VALID_STATUSES:
            raise ValueError(f"Invalid parcel status: {self.status!r}.")
        if self.assigned_driver_id is not None:
            require_non_empty(self.assigned_driver_id, "assigned_driver_id")


__all__ = ["ParcelRecord", "ParcelStatus"]

