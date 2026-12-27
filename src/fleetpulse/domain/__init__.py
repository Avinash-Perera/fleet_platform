"""Pure-Python domain layer for FleetPulse (entities and SOLID Protocol contracts)."""

from __future__ import annotations

from fleetpulse.domain.interfaces import (
    CacheProvider,
    DispatchRepository,
    RateLimiter,
    TokenVerifier,
)
from fleetpulse.domain.models import (
    AuthenticatedUser,
    DeliveryZone,
    DispatchCommand,
    Driver,
    Parcel,
    RouteStop,
    UserRole,
)

__all__ = [
    "AuthenticatedUser",
    "CacheProvider",
    "DeliveryZone",
    "DispatchCommand",
    "DispatchRepository",
    "Driver",
    "Parcel",
    "RateLimiter",
    "RouteStop",
    "TokenVerifier",
    "UserRole",
]
