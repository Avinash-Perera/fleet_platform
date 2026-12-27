"""SOLID structural typing Protocol interfaces for FleetPulse.

Each Protocol interface resides in its own dedicated module (1 interface per file)
and is re-exported here so services depend on clean abstractions.
"""

from __future__ import annotations

from fleetpulse.domain.interfaces.cache_provider import CacheProvider
from fleetpulse.domain.interfaces.dispatch_repository import DispatchRepository
from fleetpulse.domain.interfaces.rate_limiter import RateLimiter
from fleetpulse.domain.interfaces.token_verifier import TokenVerifier

__all__ = [
    "CacheProvider",
    "DispatchRepository",
    "RateLimiter",
    "TokenVerifier",
]
