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
    ParcelPage,
    ParcelRecord,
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
    "ParcelPage",
    "ParcelRecord",
    "RateLimiter",
    "RouteStop",
    "TokenVerifier",
    "UserAccount",
    "UserRepository",
    "UserRole",
    "ZonePendingSummary",
]
