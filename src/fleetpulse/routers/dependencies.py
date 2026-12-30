"""FastAPI dependency providers and request-scoped Unit of Work."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from concurrent.futures import Executor
from dataclasses import dataclass, field
from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fleetpulse.config import Settings
from fleetpulse.domain.interfaces import (
    AsyncCacheProvider,
    DispatchRepository,
    EventBroadcaster,
    UserRepository,
)
from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.exceptions import AuthenticationError
from fleetpulse.repositories.postgres_dispatch_repo import PostgresDispatchRepository
from fleetpulse.repositories.postgres_user_repo import PostgresUserRepository
from fleetpulse.routers.trace_context import set_user_id
from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.dispatch_service import DispatchService
from fleetpulse.services.idempotency_service import IdempotencyService
from fleetpulse.services.jwt_auth_service import JwtAuthService
from fleetpulse.services.optimization_service import OptimizationService
from fleetpulse.services.post_commit import PostCommitActions
from fleetpulse.services.redis_fixed_window_limiter import FixedWindowRateLimiter
from fleetpulse.services.triage_rules import TriageRuleEngine

_LOGGER = logging.getLogger(__name__)
_BEARER = HTTPBearer(auto_error=False)


@dataclass(slots=True)
class RequestUnitOfWork:
    """Per-request transaction boundary, post-commit queue, and rollback cleanup queue."""

    session: AsyncSession | None
    post_commit: PostCommitActions
    on_rollback: PostCommitActions = field(default_factory=PostCommitActions)


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_cache(request: Request) -> AsyncCacheProvider:
    return cast(AsyncCacheProvider, request.app.state.cache)


def get_broadcaster(request: Request) -> EventBroadcaster:
    return cast(EventBroadcaster, request.app.state.broadcaster)


def get_policy(request: Request) -> AuthorizationPolicy:
    return cast(AuthorizationPolicy, request.app.state.policy)


def get_auth_service(request: Request) -> JwtAuthService:
    return cast(JwtAuthService, request.app.state.auth_service)


async def get_uow(request: Request) -> AsyncIterator[RequestUnitOfWork]:
    """Commit once on success, then run post-commit actions; rollback and run cleanup on error."""
    session_factory = cast(
        async_sessionmaker[AsyncSession] | None,
        getattr(request.app.state, "session_factory", None),
    )
    post_commit = PostCommitActions()
    on_rollback = PostCommitActions()

    if session_factory is None:
        uow = RequestUnitOfWork(session=None, post_commit=post_commit, on_rollback=on_rollback)
        try:
            yield uow
        except Exception:
            await on_rollback.run(_LOGGER)
            raise
        await post_commit.run(_LOGGER)
        return

    async with session_factory() as session:
        uow = RequestUnitOfWork(session=session, post_commit=post_commit, on_rollback=on_rollback)
        try:
            yield uow
            await session.commit()
        except Exception:
            await session.rollback()
            await on_rollback.run(_LOGGER)
            raise
    # Outside the rollback block: post-commit failures never fail a committed request.
    await post_commit.run(_LOGGER)


def get_dispatch_repo(
    request: Request,
    uow: Annotated[RequestUnitOfWork, Depends(get_uow)],
) -> DispatchRepository:
    override = cast(
        DispatchRepository | None,
        getattr(request.app.state, "dispatch_repo_override", None),
    )
    if override is not None:
        return override
    if uow.session is None:
        raise RuntimeError("No database session or dispatch_repo_override configured.")
    return PostgresDispatchRepository(uow.session)


def get_user_repo(
    request: Request,
    uow: Annotated[RequestUnitOfWork, Depends(get_uow)],
) -> UserRepository:
    override = cast(
        UserRepository | None,
        getattr(request.app.state, "user_repo_override", None),
    )
    if override is not None:
        return override
    if uow.session is None:
        raise RuntimeError("No database session or user_repo_override configured.")
    return PostgresUserRepository(uow.session)


def get_dispatch_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    repo: Annotated[DispatchRepository, Depends(get_dispatch_repo)],
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
    broadcaster: Annotated[EventBroadcaster, Depends(get_broadcaster)],
    policy: Annotated[AuthorizationPolicy, Depends(get_policy)],
) -> DispatchService:
    return DispatchService(
        repo=repo,
        cache=cache,
        broadcaster=broadcaster,
        policy=policy,
        parcel_cache_ttl_seconds=settings.parcel_cache_ttl_seconds,
    )


def get_optimization_service(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    repo: Annotated[DispatchRepository, Depends(get_dispatch_repo)],
    policy: Annotated[AuthorizationPolicy, Depends(get_policy)],
) -> OptimizationService:
    executor = cast(Executor | None, getattr(request.app.state, "executor", None))
    semaphore = cast(
        asyncio.Semaphore | None,
        getattr(request.app.state, "optimize_semaphore", None),
    )
    return OptimizationService(
        repo=repo,
        policy=policy,
        executor=executor,
        max_capacity_kg=settings.optimize_max_capacity_kg,
        max_parcels=settings.optimize_max_parcels,
        max_concurrency=settings.optimize_max_concurrency,
        timeout_seconds=settings.optimize_timeout_seconds,
        semaphore=semaphore,
    )


def get_triage_engine(
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
) -> TriageRuleEngine:
    return TriageRuleEngine(cache=cache)


def get_idempotency_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
) -> IdempotencyService:
    return IdempotencyService(cache=cache, ttl_seconds=settings.idempotency_ttl_seconds)


def get_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER)],
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError("Missing Bearer token.")
    return credentials.credentials


async def get_current_user(
    request: Request,
    token: Annotated[str, Depends(get_bearer_token)],
    auth_service: Annotated[JwtAuthService, Depends(get_auth_service)],
) -> AuthenticatedUser:
    user = await auth_service.verify_active_token(token)
    set_user_id(user.user_id)
    request.state.user_id = user.user_id
    return user


def get_login_rate_limiter(
    settings: Annotated[Settings, Depends(get_app_settings)],
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
) -> FixedWindowRateLimiter:
    return FixedWindowRateLimiter(
        cache=cache,
        limit=settings.login_rate_limit,
        window_seconds=settings.login_rate_window_seconds,
    )


async def enforce_api_rate_limit(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
) -> None:
    limiter = FixedWindowRateLimiter(
        cache=cache,
        limit=settings.api_rate_limit,
        window_seconds=settings.api_rate_window_seconds,
    )
    await limiter.check(f"api:{user.user_id}")


async def enforce_triage_rate_limit(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
) -> None:
    limiter = FixedWindowRateLimiter(
        cache=cache,
        limit=settings.triage_rate_limit,
        window_seconds=settings.api_rate_window_seconds,
    )
    await limiter.check(f"triage:{user.user_id}")


__all__ = [
    "RequestUnitOfWork",
    "enforce_api_rate_limit",
    "enforce_triage_rate_limit",
    "get_app_settings",
    "get_auth_service",
    "get_bearer_token",
    "get_broadcaster",
    "get_cache",
    "get_current_user",
    "get_dispatch_repo",
    "get_dispatch_service",
    "get_idempotency_service",
    "get_login_rate_limiter",
    "get_optimization_service",
    "get_policy",
    "get_triage_engine",
    "get_uow",
    "get_user_repo",
]
