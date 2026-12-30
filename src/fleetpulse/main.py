"""FastAPI application factory with lifespan resource management."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import Executor, ProcessPoolExecutor
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.middleware.trustedhost import TrustedHostMiddleware

from fleetpulse.config import Settings, get_settings
from fleetpulse.domain.interfaces import (
    AsyncCacheProvider,
    DispatchRepository,
    EventBroadcaster,
    UserRepository,
)
from fleetpulse.repositories.database import create_engine_from_settings, create_session_factory
from fleetpulse.repositories.redis_cache_provider import RedisCacheProvider
from fleetpulse.repositories.redis_event_broadcaster import RedisEventBroadcaster
from fleetpulse.routers.auth_router import router as auth_router
from fleetpulse.routers.body_limit_middleware import BodySizeLimitMiddleware
from fleetpulse.routers.dispatch_router import router as dispatch_router
from fleetpulse.routers.errors import register_error_handlers
from fleetpulse.routers.health_router import router as health_router
from fleetpulse.routers.logging_middleware import AccessLogMiddleware
from fleetpulse.routers.optimize_router import router as optimize_router
from fleetpulse.routers.parcel_router import router as parcel_router
from fleetpulse.routers.trace_context import TraceContextMiddleware
from fleetpulse.routers.triage_router import router as triage_router
from fleetpulse.routers.ws_router import router as ws_router
from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.jwt_auth_service import JwtAuthService


def create_app(
    settings: Settings | None = None,
    *,
    dispatch_repo: DispatchRepository | None = None,
    user_repo: UserRepository | None = None,
    cache: AsyncCacheProvider | None = None,
    broadcaster: EventBroadcaster | None = None,
    executor: Executor | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    """Build a configured `FastAPI` instance.

    Migrations are intentionally NOT executed on startup; run `alembic upgrade head`
    as a separate deployment step before starting workers.
    """
    resolved = settings or get_settings()
    is_local = resolved.environment == "local"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned_engine: AsyncEngine | None = None
        owned_redis: Redis | None = None
        owned_executor: ProcessPoolExecutor | None = None

        app.state.settings = resolved
        app.state.policy = AuthorizationPolicy()
        app.state.optimize_semaphore = asyncio.Semaphore(resolved.optimize_max_concurrency)
        app.state.ws_active_connections = {}
        app.state.dispatch_repo_override = dispatch_repo
        app.state.user_repo_override = user_repo

        need_db = session_factory is None and (dispatch_repo is None or user_repo is None)
        if session_factory is not None:
            app.state.engine = None
            app.state.session_factory = session_factory
        elif need_db:
            owned_engine = create_engine_from_settings(resolved)
            app.state.engine = owned_engine
            app.state.session_factory = create_session_factory(owned_engine)
        else:
            app.state.engine = None
            app.state.session_factory = None

        if cache is None or broadcaster is None:
            owned_redis = Redis.from_url(
                resolved.redis_url,
                decode_responses=True,
                socket_connect_timeout=2.0,
                socket_timeout=2.0,
                health_check_interval=30,
            )
            app.state.redis = owned_redis
        else:
            app.state.redis = None

        if cache is not None:
            resolved_cache: AsyncCacheProvider = cache
        else:
            assert owned_redis is not None
            resolved_cache = RedisCacheProvider(owned_redis)
        if broadcaster is not None:
            resolved_broadcaster: EventBroadcaster = broadcaster
        else:
            assert owned_redis is not None
            resolved_broadcaster = RedisEventBroadcaster(owned_redis)
        app.state.cache = resolved_cache
        app.state.broadcaster = resolved_broadcaster
        app.state.auth_service = JwtAuthService(resolved, cache=resolved_cache)

        if executor is not None:
            app.state.executor = executor
        else:
            owned_executor = ProcessPoolExecutor(max_workers=resolved.optimize_max_concurrency)
            app.state.executor = owned_executor

        try:
            yield
        finally:
            if owned_executor is not None:
                owned_executor.shutdown(wait=True, cancel_futures=True)
            if owned_redis is not None:
                await owned_redis.aclose()
            if owned_engine is not None:
                await owned_engine.dispose()

    app = FastAPI(
        title="FleetPulse Platform API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if is_local else None,
        redoc_url="/redoc" if is_local else None,
        openapi_url="/openapi.json" if is_local else None,
    )

    # Starlette executes add_middleware in LIFO order (last added = outermost).
    app.add_middleware(BodySizeLimitMiddleware, max_body_bytes=resolved.max_request_body_bytes)
    app.add_middleware(AccessLogMiddleware)
    if resolved.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved.cors_allow_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    if resolved.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=resolved.allowed_hosts)
    app.add_middleware(TraceContextMiddleware)
    register_error_handlers(app)

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(parcel_router)
    app.include_router(dispatch_router)
    app.include_router(triage_router)
    app.include_router(optimize_router)
    app.include_router(ws_router)

    return app


__all__ = ["create_app"]
