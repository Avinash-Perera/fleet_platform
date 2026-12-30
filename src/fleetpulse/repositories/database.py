"""Async SQLAlchemy engine and session factory construction."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from fleetpulse.config import Settings


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Build the process-wide `AsyncEngine` with pool bounds and server timeouts."""
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,  # transparently replaces connections killed by the server/LB
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_recycle=1800,
        pool_timeout=30,
        connect_args={
            "server_settings": {
                "statement_timeout": f"{settings.db_statement_timeout_ms}ms",
                "lock_timeout": f"{settings.db_lock_timeout_ms}ms",
                "idle_in_transaction_session_timeout": f"{settings.db_idle_in_tx_timeout_ms}ms",
            }
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build the session factory; `expire_on_commit=False` prevents lazy-load `MissingGreenlet`."""
    return async_sessionmaker(engine, expire_on_commit=False)


__all__ = ["create_engine_from_settings", "create_session_factory"]
