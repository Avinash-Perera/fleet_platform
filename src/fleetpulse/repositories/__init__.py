"""Data access layer implementing `fleetpulse.domain.interfaces` — Milestone 1B."""

from __future__ import annotations

from fleetpulse.repositories.database import create_engine_from_settings, create_session_factory
from fleetpulse.repositories.in_memory_dispatch_repo import InMemoryDispatchRepository
from fleetpulse.repositories.in_memory_user_repo import InMemoryUserRepository
from fleetpulse.repositories.postgres_dispatch_repo import PostgresDispatchRepository
from fleetpulse.repositories.postgres_user_repo import PostgresUserRepository
from fleetpulse.repositories.redis_cache_provider import (
    InMemoryAsyncCacheAdapter,
    RedisCacheProvider,
)
from fleetpulse.repositories.redis_event_broadcaster import (
    InMemoryEventBroadcaster,
    RedisEventBroadcaster,
)

__all__ = [
    "InMemoryAsyncCacheAdapter",
    "InMemoryDispatchRepository",
    "InMemoryEventBroadcaster",
    "InMemoryUserRepository",
    "PostgresDispatchRepository",
    "PostgresUserRepository",
    "RedisCacheProvider",
    "RedisEventBroadcaster",
    "create_engine_from_settings",
    "create_session_factory",
]
