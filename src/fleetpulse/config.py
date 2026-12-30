"""12-Factor application settings loaded from `FLEETPULSE_*` environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-32-bytes-min"


class Settings(BaseSettings):
    """Typed runtime configuration."""

    model_config = SettingsConfigDict(env_prefix="FLEETPULSE_", env_file=".env", extra="ignore")

    environment: str = "local"
    database_url: str = "postgresql+asyncpg://fleetpulse:fleetpulse@localhost:5432/fleetpulse"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret_key: str = Field(default=_DEFAULT_DEV_JWT_SECRET, min_length=16)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, gt=0)

    # DB pool & Postgres server-side timeout guards
    db_pool_size: int = Field(default=5, gt=0)
    db_max_overflow: int = Field(default=5, ge=0)
    db_statement_timeout_ms: int = Field(default=5000, gt=0)
    db_lock_timeout_ms: int = Field(default=2000, gt=0)
    db_idle_in_tx_timeout_ms: int = Field(default=10000, gt=0)

    # Cache & CORS
    parcel_cache_ttl_seconds: int = Field(default=60, gt=0)
    cors_allow_origins: list[str] = Field(default_factory=list)

    # HTTP hardening, idempotency, WebSocket bounds, and readiness probes
    max_request_body_bytes: int = Field(default=1_048_576, gt=0)
    allowed_hosts: list[str] = Field(default_factory=list)
    idempotency_ttl_seconds: int = Field(default=86_400, gt=0)
    ws_max_queue_size: int = Field(default=64, gt=0)
    ws_heartbeat_seconds: float = Field(default=25.0, gt=0)
    ws_max_connections_per_user: int = Field(default=5, gt=0)
    readiness_timeout_seconds: float = Field(default=2.0, gt=0)

    # Rate limits (Day 1 defaults retained for backward compatibility)
    rate_limit_requests: int = Field(default=100, gt=0)
    rate_limit_window_seconds: int = Field(default=60, gt=0)
    login_rate_limit: int = Field(default=5, gt=0)
    login_rate_window_seconds: int = Field(default=60, gt=0)
    api_rate_limit: int = Field(default=100, gt=0)
    api_rate_window_seconds: int = Field(default=60, gt=0)
    triage_rate_limit: int = Field(default=10, gt=0)

    # Payload optimization safety caps
    optimize_max_capacity_kg: int = Field(default=5000, gt=0)
    optimize_max_parcels: int = Field(default=500, gt=0)
    optimize_max_concurrency: int = Field(default=2, gt=0)
    optimize_timeout_seconds: int = Field(default=10, gt=0)

    @model_validator(mode="after")
    def _validate_jwt_secret_for_environment(self) -> Self:
        if self.environment != "local" and (
            self.jwt_secret_key == _DEFAULT_DEV_JWT_SECRET
            or len(self.jwt_secret_key.encode("utf-8")) < 32
        ):
            raise ValueError(
                "Non-local environments require a custom jwt_secret_key of at least 32 bytes."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide cached `Settings` instance."""
    return Settings()


__all__ = ["Settings", "get_settings"]
