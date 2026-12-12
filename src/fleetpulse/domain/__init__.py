"""Pure-Python domain layer for FleetPulse (entities and SOLID Protocol contracts)."""

from __future__ import annotations

from fleetpulse.domain.interfaces import CacheProvider, DispatchRepository, RateLimiter
from fleetpulse.domain.models import (
    DeliveryZone,
    DispatchCommand,
    Driver,
    Parcel,
    RouteStop,
)

__all__ = [
    "CacheProvider",
    "DeliveryZone",
    "DispatchCommand",
    "DispatchRepository",
    "Driver",
    "Parcel",
    "RateLimiter",
    "RouteStop",
]
