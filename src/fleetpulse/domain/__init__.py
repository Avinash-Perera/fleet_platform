"""Pure-Python domain layer for FleetPulse (entities and SOLID Protocol contracts)."""

from __future__ import annotations

from fleetpulse.domain.interfaces import (
    AsyncCacheProvider,
    CacheProvider,
    DispatchRepository,
    EventBroadcaster,
    RateLimiter,
    TokenVerifier,
    UserRepository,
)
from fleetpulse.domain.models import (
    AuthenticatedUser,
    DeliveryZone,
    DispatchCommand,
    Driver,
    Parcel,
    ParcelDetails,
    RouteStop,
    UserAccount,
    UserRole,
    ZonePendingSummary,
)

__all__ = [
    "AsyncCacheProvider",
    "AuthenticatedUser",
    "CacheProvider",
    "DeliveryZone",
    "DispatchCommand",
    "DispatchRepository",
    "Driver",
    "EventBroadcaster",
    "Parcel",
    "ParcelDetails",
    "RateLimiter",
    "RouteStop",
    "TokenVerifier",
    "UserAccount",
    "UserRepository",
    "UserRole",
    "ZonePendingSummary",
]
