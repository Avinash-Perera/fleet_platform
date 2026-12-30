"""Trace ID and user ID ContextVars plus pure ASGI middleware echoing `X-Trace-ID`."""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar, Token

from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

TRACE_ID_HEADER = "X-Trace-ID"
_TRACE_ID_HEADER_BYTES = b"x-trace-id"
_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_TRACE_ID_VAR: ContextVar[str] = ContextVar("fleetpulse_trace_id", default="")
_USER_ID_VAR: ContextVar[str | None] = ContextVar("fleetpulse_user_id", default=None)


def resolve_trace_id(raw_value: str | None) -> str:
    """Accept inbound `X-Trace-ID` only if strictly alphanumeric/hyphen (1-64 chars)."""
    if raw_value is not None and _TRACE_ID_RE.fullmatch(raw_value):
        return raw_value
    return str(uuid.uuid4())


def get_trace_id(request: Request | None = None) -> str:
    """Return the active trace ID from ContextVar, request state, or a new UUID4."""
    current = _TRACE_ID_VAR.get()
    if current:
        return current
    if request is not None:
        state_trace = getattr(request.state, "trace_id", None)
        if isinstance(state_trace, str) and state_trace:
            return state_trace
    return str(uuid.uuid4())


def get_user_id(request: Request | None = None) -> str | None:
    """Return the authenticated user ID bound to the current context, if any."""
    current = _USER_ID_VAR.get()
    if current is not None:
        return current
    if request is not None:
        state_user = getattr(request.state, "user_id", None)
        if isinstance(state_user, str) and state_user:
            return state_user
    return None


def set_user_id(user_id: str | None) -> Token[str | None]:
    """Bind `user_id` into the active async context for structured logging."""
    return _USER_ID_VAR.set(user_id)


def reset_user_id(token: Token[str | None]) -> None:
    """Restore the previous `user_id` context binding."""
    _USER_ID_VAR.reset(token)


class TraceContextMiddleware:
    """Pure ASGI middleware propagating and echoing a validated `X-Trace-ID` header."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self._app(scope, receive, send)
            return

        inbound: str | None = None
        for name, value in scope.get("headers", ()):
            if name.lower() == _TRACE_ID_HEADER_BYTES:
                inbound = value.decode("latin-1")
                break

        trace_id = resolve_trace_id(inbound)
        state = scope.setdefault("state", {})
        state["trace_id"] = trace_id
        state["user_id"] = None
        trace_token = _TRACE_ID_VAR.set(trace_id)
        user_token = _USER_ID_VAR.set(None)

        async def send_with_trace_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", ()))
                filtered = [
                    pair for pair in raw_headers if pair[0].lower() != _TRACE_ID_HEADER_BYTES
                ]
                filtered.append((_TRACE_ID_HEADER_BYTES, trace_id.encode("latin-1")))
                message["headers"] = filtered
            await send(message)

        try:
            await self._app(scope, receive, send_with_trace_header)
        finally:
            _USER_ID_VAR.reset(user_token)
            _TRACE_ID_VAR.reset(trace_token)


__all__ = [
    "TRACE_ID_HEADER",
    "TraceContextMiddleware",
    "get_trace_id",
    "get_user_id",
    "reset_user_id",
    "resolve_trace_id",
    "set_user_id",
]
