"""SOLID structural typing Protocol interfaces for FleetPulse.

Each Protocol interface resides in its own dedicated module (1 interface per file)
and is re-exported here so services depend on clean abstractions.
"""

from __future__ import annotations

from fleetpulse.domain.interfaces.async_cache_provider import AsyncCacheProvider
from fleetpulse.domain.interfaces.cache_provider import CacheProvider
from fleetpulse.domain.interfaces.dispatch_repository import DispatchRepository
from fleetpulse.domain.interfaces.event_broadcaster import EventBroadcaster
from fleetpulse.domain.interfaces.rate_limiter import RateLimiter
from fleetpulse.domain.interfaces.token_verifier import TokenVerifier
from fleetpulse.domain.interfaces.user_repository import UserRepository

__all__ = [
    "AsyncCacheProvider",
    "CacheProvider",
    "DispatchRepository",
    "EventBroadcaster",
    "RateLimiter",
    "TokenVerifier",
    "UserRepository",
]
