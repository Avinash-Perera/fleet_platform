"""Liveness (`/healthz`) and bounded readiness (`/readyz`) probe endpoints."""

from __future__ import annotations

import asyncio
from typing import cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fleetpulse.config import Settings
from fleetpulse.domain.interfaces import AsyncCacheProvider
from fleetpulse.routers.errors import problem_response, problem_responses

router = APIRouter(tags=["health"])


async def _check_database(request: Request, timeout_seconds: float) -> str:
    session_factory = cast(
        async_sessionmaker[AsyncSession] | None,
        getattr(request.app.state, "session_factory", None),
    )
    if session_factory is None:
        return "ok" if getattr(request.app.state, "dispatch_repo_override", None) else "error"

    async def _probe() -> None:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(_probe(), timeout=timeout_seconds)
    except Exception:
        return "error"
    return "ok"


async def _check_cache(request: Request, timeout_seconds: float) -> str:
    redis_client = cast(Redis | None, getattr(request.app.state, "redis", None))
    cache = cast(AsyncCacheProvider | None, getattr(request.app.state, "cache", None))

    async def _probe() -> None:
        if redis_client is not None:
            await redis_client.ping()
        elif cache is not None:
            await cache.get("__readyz__")
        else:
            raise RuntimeError("No cache configured.")

    try:
        await asyncio.wait_for(_probe(), timeout=timeout_seconds)
    except Exception:
        return "error"
    return "ok"


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness probe with zero external dependencies."""
    return {"status": "ok"}


@router.get("/readyz", responses=problem_responses(503))
async def readyz(request: Request) -> JSONResponse:
    """Readiness probe verifying bounded DB and cache connectivity."""
    settings = cast(Settings, request.app.state.settings)
    timeout = settings.readiness_timeout_seconds
    db_status, cache_status = await asyncio.gather(
        _check_database(request, timeout),
        _check_cache(request, timeout),
    )
    checks = {"database": db_status, "cache": cache_status}
    if db_status == "ok" and cache_status == "ok":
        return JSONResponse(status_code=200, content={"status": "ready", "checks": checks})

    failing = ", ".join(k for k, v in checks.items() if v != "ok")
    return problem_response(
        request=request,
        status=503,
        title="Service Unavailable",
        detail=f"Dependency check failed: {failing}.",
    )


__all__ = ["router"]
