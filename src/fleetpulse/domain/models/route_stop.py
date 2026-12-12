"""RouteStop domain entity."""

from __future__ import annotations

from dataclasses import dataclass

from fleetpulse.domain.models._validators import require_finite, require_non_empty


@dataclass(frozen=True, slots=True)
class RouteStop:
    """A single geospatial waypoint along a driver's delivery itinerary."""

    stop_id: str
    zone_id: str
    latitude: float
    longitude: float
    sequence_index: int = 0
    road_surface: str = "paved"

    def __post_init__(self) -> None:
        require_non_empty(self.stop_id, "stop_id")
        require_non_empty(self.zone_id, "zone_id")
        require_finite(self.latitude, "latitude")
        require_finite(self.longitude, "longitude")
        if not -90.0 <= self.latitude <= 90.0:
            raise ValueError("latitude must be between -90.0 and 90.0 inclusive.")
        if not -180.0 <= self.longitude <= 180.0:
            raise ValueError("longitude must be between -180.0 and 180.0 inclusive.")
        if self.sequence_index < 0:
            raise ValueError("sequence_index must be non-negative.")
        require_non_empty(self.road_surface, "road_surface")


__all__ = ["RouteStop"]
