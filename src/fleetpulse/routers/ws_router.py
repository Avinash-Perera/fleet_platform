"""Authenticated WebSocket dispatch stream using single-use cache tickets."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import cast

from fastapi import APIRouter, Query, WebSocket
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.websockets import WebSocketDisconnect

from fleetpulse.domain.interfaces import AsyncCacheProvider, EventBroadcaster, UserRepository
from fleetpulse.domain.models import AuthenticatedUser, UserRole
from fleetpulse.exceptions import AuthorizationError, FleetPulseError
from fleetpulse.repositories.postgres_user_repo import PostgresUserRepository
from fleetpulse.routers.auth_router import WS_TICKET_PREFIX
from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.jwt_auth_service import JwtAuthService

router = APIRouter(tags=["websocket"])

WS_CLOSE_UNAUTHORIZED = 4401
WS_CLOSE_FORBIDDEN = 4403


def _parse_ticket_payload(raw: str) -> tuple[AuthenticatedUser, str, int] | None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    user_id = data.get("user_id")
    jti_hash = data.get("jti_hash")
    role_raw = data.get("role")
    zones = data.get("zones")
    scopes = data.get("scopes")
    iat = data.get("iat")
    if (
        not isinstance(user_id, str)
        or not isinstance(jti_hash, str)
        or not isinstance(role_raw, str)
        or not isinstance(zones, list)
        or not isinstance(scopes, list)
        or isinstance(iat, bool)
        or not isinstance(iat, int)
    ):
        return None
    try:
        principal = AuthenticatedUser(
            user_id=user_id,
            role=UserRole(role_raw),
            assigned_zones=frozenset(zones),
            scopes=frozenset(scopes),
        )
    except (ValueError, TypeError):
        return None
    return principal, jti_hash, iat


async def _authenticate_ws_ticket(
    websocket: WebSocket,
    ticket: str | None,
) -> AuthenticatedUser | None:
    if not ticket or not ticket.strip():
        return None
    cache = cast(AsyncCacheProvider, websocket.app.state.cache)
    auth_service = cast(JwtAuthService, websocket.app.state.auth_service)
    user_repo_override = cast(
        UserRepository | None,
        getattr(websocket.app.state, "user_repo_override", None),
    )

    try:
        raw = await cache.pop(f"{WS_TICKET_PREFIX}{ticket}")
    except FleetPulseError:
        return None
    if raw is None:
        return None

    parsed = _parse_ticket_payload(raw)
    if parsed is None:
        return None
    principal, jti_digest, iat = parsed

    try:
        if await auth_service.is_jti_hash_revoked(jti_digest):
            return None
        if await auth_service.is_user_token_revoked_by_timestamp(principal.user_id, iat):
            return None
        if user_repo_override is not None:
            account = await user_repo_override.get_by_id(principal.user_id)
            if account is not None and not account.is_active:
                return None
        else:
            session_factory = cast(
                async_sessionmaker[AsyncSession] | None,
                getattr(websocket.app.state, "session_factory", None),
            )
            if session_factory is not None:
                async with session_factory() as session:
                    account = await PostgresUserRepository(session).get_by_id(principal.user_id)
                    if account is not None and not account.is_active:
                        return None
    except FleetPulseError:
        return None
    return principal


@router.websocket("/ws/dispatch/{zone_id}")
async def dispatch_zone_stream(
    websocket: WebSocket,
    zone_id: str,
    ticket: str | None = Query(default=None),
) -> None:
    """Subscribe to real-time dispatch events for `zone_id` after ticket + ABAC verification."""
    principal = await _authenticate_ws_ticket(websocket, ticket)
    if principal is None:
        await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
        return

    policy = cast(AuthorizationPolicy, websocket.app.state.policy)
    try:
        policy.authorize_ws_subscribe(principal, zone_id)
    except AuthorizationError:
        await websocket.close(code=WS_CLOSE_FORBIDDEN)
        return

    await websocket.accept()
    broadcaster = cast(EventBroadcaster, websocket.app.state.broadcaster)
    stream = cast(AsyncGenerator[str], broadcaster.subscribe(f"zone:{zone_id}"))

    async with aclosing(stream):

        async def _relay() -> None:
            async for payload in stream:
                await websocket.send_text(payload)

        async def _watch_disconnect() -> None:
            try:
                while True:
                    frame = await websocket.receive()
                    if frame.get("type") == "websocket.disconnect":
                        return
            except WebSocketDisconnect:
                return

        relay_task = asyncio.create_task(_relay())
        disconnect_task = asyncio.create_task(_watch_disconnect())
        try:
            done, pending = await asyncio.wait(
                {relay_task, disconnect_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                exc = task.exception()
                if exc is not None and not isinstance(exc, WebSocketDisconnect):
                    raise exc
        finally:
            for task in (relay_task, disconnect_task):
                if not task.done():
                    task.cancel()


__all__ = ["WS_CLOSE_FORBIDDEN", "WS_CLOSE_UNAUTHORIZED", "router"]
