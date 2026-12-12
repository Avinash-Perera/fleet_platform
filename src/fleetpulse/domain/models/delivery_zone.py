"""DeliveryZone domain entity."""

from __future__ import annotations

from dataclasses import dataclass

from fleetpulse.domain.models._validators import require_non_empty


@dataclass(frozen=True, slots=True)
class DeliveryZone:
    """A hierarchical geographic dispatch zone (e.g., Colombo -> Western Province)."""

    zone_id: str
    name: str
    region: str
    parent_zone_id: str | None = None
    sla_target_minutes: int = 120

    def __post_init__(self) -> None:
        require_non_empty(self.zone_id, "zone_id")
        require_non_empty(self.name, "name")
        require_non_empty(self.region, "region")
        if self.parent_zone_id is not None:
            require_non_empty(self.parent_zone_id, "parent_zone_id")
            if self.parent_zone_id == self.zone_id:
                raise ValueError("parent_zone_id cannot reference the zone itself.")
        if self.sla_target_minutes <= 0:
            raise ValueError("sla_target_minutes must be strictly positive.")


__all__ = ["DeliveryZone"]
