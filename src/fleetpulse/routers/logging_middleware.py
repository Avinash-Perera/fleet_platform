"""Structured JSON log formatter with secret redaction and ASGI access-log middleware."""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fleetpulse.routers.trace_context import get_trace_id, get_user_id

_REDACTED = "[REDACTED]"
_TICKET_QUERY_RE = re.compile(r"([?&]ticket=)[^&\s\"']+", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_AUTH_HEADER_RE = re.compile(r"(authorization\s*[:=]\s*)[^\s,;\"']+", re.IGNORECASE)
_SECRET_KV_RE = re.compile(
    r"((?:password|passwd|secret|access_token)\s*[\"']?\s*[:=]\s*[\"']?)[^\"'\s,&}]+",
    re.IGNORECASE,
)
_SENSITIVE_KEYS = frozenset({"authorization", "password", "passwd", "secret", "ticket"})
_SAFE_EXTRA_KEYS = ("method", "path", "status_code", "duration_ms")


def redact_sensitive_text(text: str) -> str:
    """Scrub tickets, Bearer tokens, Authorization headers, and secrets from log text."""
    redacted = _TICKET_QUERY_RE.sub(rf"\1{_REDACTED}", text)
    redacted = _BEARER_RE.sub(rf"\1{_REDACTED}", redacted)
    redacted = _AUTH_HEADER_RE.sub(rf"\1{_REDACTED}", redacted)
    redacted = _SECRET_KV_RE.sub(rf"\1{_REDACTED}", redacted)
    return redacted


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON formatter attaching `trace_id` and `user_id` with redaction."""

    def format(self, record: logging.LogRecord) -> str:
        raw_message = record.getMessage()
        trace_id = getattr(record, "trace_id", None) or get_trace_id()
        user_id = getattr(record, "user_id", None)
        if user_id is None:
            user_id = get_user_id()

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(raw_message),
            "trace_id": trace_id,
            "user_id": user_id,
        }
        for key in _SAFE_EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = redact_sensitive_text(value) if isinstance(value, str) else value

        if record.exc_info:
            payload["exception"] = redact_sensitive_text(self.formatException(record.exc_info))

        # Never leak sensitive extra fields even if a caller passes them explicitly.
        for key in list(payload):
            if key.lower() in _SENSITIVE_KEYS:
                payload[key] = _REDACTED

        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


class AccessLogMiddleware:
    """Pure ASGI HTTP access logger emitting duration, status, trace_id, and user_id."""

    def __init__(self, app: ASGIApp, logger_name: str = "fleetpulse.access") -> None:
        self._app = app
        self._logger = logging.getLogger(logger_name)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        method = str(scope.get("method", ""))
        path = str(scope.get("path", ""))
        raw_query = scope.get("query_string", b"")
        query_str = raw_query.decode("latin-1") if isinstance(raw_query, bytes) else str(raw_query)
        full_path = f"{path}?{query_str}" if query_str else path
        safe_path = redact_sensitive_text(full_path)

        status_code = 500
        started = time.perf_counter()

        async def send_capture(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self._app(scope, receive, send_capture)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            state = scope.get("state") or {}
            trace_id = state.get("trace_id") or get_trace_id()
            user_id = state.get("user_id") if state.get("user_id") is not None else get_user_id()
            self._logger.info(
                "%s %s -> %d (%.2fms)",
                method,
                safe_path,
                status_code,
                duration_ms,
                extra={
                    "method": method,
                    "path": safe_path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    "trace_id": trace_id,
                    "user_id": user_id,
                },
            )


__all__ = ["AccessLogMiddleware", "JsonLogFormatter", "redact_sensitive_text"]
