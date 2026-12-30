"""Hardened authenticated WebSocket dispatch stream.

Features:
- Pre-accept Origin validation (4403) when `cors_allow_origins` is configured.
- Atomic single-use cache ticket consumption (`GETDEL` / `pop`, 4401 on replay/expiry/revocation).
- Zone RBAC/ABAC check (4403).
- Per-user concurrent connection cap (4429), always decremented in `finally:`.
- Bounded outbound `asyncio.Queue` evicting slow consumers with code 4408.
- Periodic heartbeat frames + mid-connection expiry/revocation re-checks (4401).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass
from typing import cast

from fastapi import APIRouter, Query, WebSocket
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.websockets import WebSocketDisconnect

from fleetpulse.config import Settings
from fleetpulse.domain.interfaces import AsyncCacheProvider, EventBroadcaster, UserRepository
from fleetpulse.domain.models import AuthenticatedUser, UserRole
from fleetpulse.exceptions import AuthorizationError, FleetPulseError
from fleetpulse.repositories.postgres_user_repo import PostgresUserRepository
from fleetpulse.routers.auth_router import WS_TICKET_PREFIX
from fleetpulse.routers.trace_context import reset_user_id, set_user_id
from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.jwt_auth_service import JwtAuthService

router = APIRouter(tags=["websocket"])

WS_CLOSE_UNAUTHORIZED = 4401
WS_CLOSE_FORBIDDEN = 4403
WS_CLOSE_SLOW_CONSUMER = 4408
WS_CLOSE_TOO_MANY_CONNECTIONS = 4429


class _SlowConsumerError(Exception):
    """Internal signal when a client's bounded outbound queue overflows."""


class _SessionRevokedError(Exception):
    """Internal signal when a connected client's token expires or is revoked."""


@dataclass(frozen=True, slots=True)
class _TicketSession:
    principal: AuthenticatedUser
    jti_hash: str
    iat: int
    exp: int


def _parse_ticket_payload(raw: str) -> _TicketSession | None:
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
    exp = data.get("exp")
    if (
        not isinstance(user_id, str)
        or not isinstance(jti_hash, str)
        or not isinstance(role_raw, str)
        or not isinstance(zones, list)
        or not isinstance(scopes, list)
        or isinstance(iat, bool)
        or not isinstance(iat, int)
        or isinstance(exp, bool)
        or not isinstance(exp, int)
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
    return _TicketSession(principal=principal, jti_hash=jti_hash, iat=iat, exp=exp)


def _is_origin_allowed(websocket: WebSocket, settings: Settings) -> bool:
    if not settings.cors_allow_origins:
        return True
    origin = websocket.headers.get("origin")
    if origin is None:
        return settings.environment == "local"
    if "*" in settings.cors_allow_origins:
        return True
    return origin in settings.cors_allow_origins


async def _is_session_still_valid(
    auth_service: JwtAuthService,
    session: _TicketSession,
) -> bool:
    if auth_service.now_timestamp() >= session.exp:
        return False
    try:
        if await auth_service.is_jti_hash_revoked(session.jti_hash):
            return False
        if await auth_service.is_user_token_revoked_by_timestamp(
            session.principal.user_id, session.iat
        ):
            return False
    except FleetPulseError:
        return False
    return True


async def _authenticate_ws_ticket(
    websocket: WebSocket,
    ticket: str | None,
) -> _TicketSession | None:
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

    ticket_session = _parse_ticket_payload(raw)
    if ticket_session is None:
        return None

    if not await _is_session_still_valid(auth_service, ticket_session):
        return None

    try:
        if user_repo_override is not None:
            account = await user_repo_override.get_by_id(ticket_session.principal.user_id)
            if account is not None and not account.is_active:
                return None
        else:
            session_factory = cast(
                async_sessionmaker[AsyncSession] | None,
                getattr(websocket.app.state, "session_factory", None),
            )
            if session_factory is not None:
                async with session_factory() as db_session:
                    account = await PostgresUserRepository(db_session).get_by_id(
                        ticket_session.principal.user_id
                    )
                    if account is not None and not account.is_active:
                        return None
    except FleetPulseError:
        return None
    return ticket_session


def _get_connection_counts(websocket: WebSocket) -> dict[str, int]:
    counts = cast(
        dict[str, int] | None, getattr(websocket.app.state, "ws_active_connections", None)
    )
    if counts is None:
        counts = {}
        websocket.app.state.ws_active_connections = counts
    return counts


@router.websocket("/ws/dispatch/{zone_id}")
async def dispatch_zone_stream(
    websocket: WebSocket,
    zone_id: str,
    ticket: str | None = Query(default=None),
) -> None:
    """Subscribe to dispatch events for `zone_id` with full lifecycle hardening."""
    settings = cast(Settings, websocket.app.state.settings)
    if not _is_origin_allowed(websocket, settings):
        await websocket.close(code=WS_CLOSE_FORBIDDEN)
        return

    ticket_session = await _authenticate_ws_ticket(websocket, ticket)
    if ticket_session is None:
        await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
        return

    principal = ticket_session.principal
    policy = cast(AuthorizationPolicy, websocket.app.state.policy)
    try:
        policy.authorize_ws_subscribe(principal, zone_id)
    except AuthorizationError:
        await websocket.close(code=WS_CLOSE_FORBIDDEN)
        return

    connections = _get_connection_counts(websocket)
    current_count = connections.get(principal.user_id, 0)
    if current_count >= settings.ws_max_connections_per_user:
        await websocket.close(code=WS_CLOSE_TOO_MANY_CONNECTIONS)
        return

    connections[principal.user_id] = current_count + 1
    user_token = set_user_id(principal.user_id)
    websocket.state.user_id = principal.user_id
    auth_service = cast(JwtAuthService, websocket.app.state.auth_service)
    broadcaster = cast(EventBroadcaster, websocket.app.state.broadcaster)
    heartbeat_payload = json.dumps(
        {"event_type": "HEARTBEAT", "zone_id": zone_id, "schema_version": 1},
        separators=(",", ":"),
    )

    try:
        await websocket.accept()
        outbound_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=settings.ws_max_queue_size)
        stream = cast(AsyncGenerator[str], broadcaster.subscribe(f"zone:{zone_id}"))

        async with aclosing(stream):

            async def _pump_stream() -> None:
                async for payload in stream:
                    try:
                        outbound_queue.put_nowait(payload)
                    except asyncio.QueueFull as exc:
                        raise _SlowConsumerError from exc

            async def _sender() -> None:
                while True:
                    payload = await outbound_queue.get()
                    await websocket.send_text(payload)

            async def _heartbeat() -> None:
                while True:
                    await asyncio.sleep(settings.ws_heartbeat_seconds)
                    if not await _is_session_still_valid(auth_service, ticket_session):
                        raise _SessionRevokedError
                    try:
                        outbound_queue.put_nowait(heartbeat_payload)
                    except asyncio.QueueFull as exc:
                        raise _SlowConsumerError from exc

            async def _watch_disconnect() -> None:
                try:
                    while True:
                        frame = await websocket.receive()
                        if frame.get("type") == "websocket.disconnect":
                            return
                except WebSocketDisconnect:
                    return

            tasks = {
                asyncio.create_task(_pump_stream()),
                asyncio.create_task(_sender()),
                asyncio.create_task(_heartbeat()),
                asyncio.create_task(_watch_disconnect()),
            }
            close_code: int | None = None
            try:
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    exc = task.exception()
                    if isinstance(exc, _SlowConsumerError):
                        close_code = WS_CLOSE_SLOW_CONSUMER
                    elif isinstance(exc, _SessionRevokedError):
                        close_code = WS_CLOSE_UNAUTHORIZED
                    elif exc is not None and not isinstance(exc, WebSocketDisconnect):
                        raise exc
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()

            if close_code is not None:
                with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                    await websocket.close(code=close_code)
    finally:
        reset_user_id(user_token)
        remaining = connections.get(principal.user_id, 1) - 1
        if remaining <= 0:
            connections.pop(principal.user_id, None)
        else:
            connections[principal.user_id] = remaining


__all__ = [
    "WS_CLOSE_FORBIDDEN",
    "WS_CLOSE_SLOW_CONSUMER",
    "WS_CLOSE_TOO_MANY_CONNECTIONS",
    "WS_CLOSE_UNAUTHORIZED",
    "router",
]
