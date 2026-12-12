"""Driver domain entity."""

from __future__ import annotations

from dataclasses import dataclass

from fleetpulse.domain.models._validators import require_finite, require_non_empty


@dataclass(frozen=True, slots=True)
class Driver:
    """A fleet courier or vehicle operator assigned to a delivery zone."""

    driver_id: str
    name: str
    zone_id: str
    max_capacity_kg: float
    active: bool = True

    def __post_init__(self) -> None:
        require_non_empty(self.driver_id, "driver_id")
        require_non_empty(self.name, "name")
        require_non_empty(self.zone_id, "zone_id")
        require_finite(self.max_capacity_kg, "max_capacity_kg")
        if self.max_capacity_kg <= 0.0:
            raise ValueError("max_capacity_kg must be strictly positive.")


__all__ = ["Driver"]
