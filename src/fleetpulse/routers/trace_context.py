"""Trace ID ContextVar and pure ASGI middleware echoing `X-Trace-ID`."""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar

from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

TRACE_ID_HEADER = "X-Trace-ID"
_TRACE_ID_HEADER_BYTES = b"x-trace-id"
_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_TRACE_ID_VAR: ContextVar[str] = ContextVar("fleetpulse_trace_id", default="")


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
        scope.setdefault("state", {})["trace_id"] = trace_id
        token = _TRACE_ID_VAR.set(trace_id)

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
            _TRACE_ID_VAR.reset(token)


__all__ = ["TRACE_ID_HEADER", "TraceContextMiddleware", "get_trace_id", "resolve_trace_id"]

