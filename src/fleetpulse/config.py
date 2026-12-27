"""12-Factor application settings loaded from `FLEETPULSE_*` environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration."""

    model_config = SettingsConfigDict(env_prefix="FLEETPULSE_", env_file=".env", extra="ignore")

    environment: str = "local"
    database_url: str = "postgresql+asyncpg://fleetpulse:fleetpulse@localhost:5432/fleetpulse"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str = Field(
        default="dev-only-insecure-secret-change-me-32-bytes-min", min_length=16
    )
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, gt=0)
    rate_limit_requests: int = Field(default=100, gt=0)
    rate_limit_window_seconds: int = Field(default=60, gt=0)


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide cached `Settings` instance."""
    return Settings()


__all__ = ["Settings", "get_settings"]
