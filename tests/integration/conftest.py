"""Live PostgreSQL & Redis integration fixtures (auto-skip cleanly when offline)."""

from __future__ import annotations

import socket
from collections.abc import AsyncIterator
from urllib.parse import urlparse

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from fleetpulse.config import Settings, get_settings
from fleetpulse.repositories.database import create_engine_from_settings, create_session_factory
from fleetpulse.repositories.orm_models import Base


def _is_reachable(url: str, default_port: int) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or default_port
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def integration_settings() -> Settings:
    return get_settings()


@pytest.fixture
async def pg_session_factory(
    integration_settings: Settings,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    if not _is_reachable(integration_settings.database_url, 5432):
        pytest.skip("PostgreSQL is not reachable at FLEETPULSE_DATABASE_URL.")

    engine: AsyncEngine = create_engine_from_settings(integration_settings)
    factory = create_session_factory(engine)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE TABLE dispatch_commands, parcels, drivers, delivery_zones, users "
                    "CASCADE"
                )
            )
        yield factory
    finally:
        await engine.dispose()


@pytest.fixture
async def live_redis_url(integration_settings: Settings) -> str:
    if not _is_reachable(integration_settings.redis_url, 6379):
        pytest.skip("Redis is not reachable at FLEETPULSE_REDIS_URL.")
    return integration_settings.redis_url


@pytest.fixture
async def redis_client(live_redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(live_redis_url, decode_responses=True, socket_timeout=2.0)
    try:
        await client.ping()
        yield client
    finally:
        await client.aclose()
