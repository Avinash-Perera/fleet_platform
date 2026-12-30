"""Pure ASGI request body-size limit middleware returning RFC 7807 HTTP 413."""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fleetpulse.routers.errors import PROBLEM_MEDIA_TYPE
from fleetpulse.routers.trace_context import TRACE_ID_HEADER, get_trace_id


async def _send_413(scope: Scope, send: Send, max_body_bytes: int) -> None:
    state = scope.get("state") or {}
    trace_id = state.get("trace_id")
    if not isinstance(trace_id, str) or not trace_id:
        trace_id = get_trace_id()
    body = json.dumps(
        {
            "type": "about:blank",
            "title": "Payload Too Large",
            "status": 413,
            "detail": f"Request body exceeds maximum allowed size of {max_body_bytes} bytes.",
            "trace_id": trace_id,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", PROBLEM_MEDIA_TYPE.encode("latin-1")),
                (b"content-length", str(len(body)).encode("latin-1")),
                (TRACE_ID_HEADER.lower().encode("latin-1"), trace_id.encode("latin-1")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


class BodySizeLimitMiddleware:
    """Rejects oversized `Content-Length` headers and chunked request bodies with HTTP 413."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self._app = app
        self._max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        for name, value in scope.get("headers", ()):
            if name.lower() == b"content-length":
                try:
                    content_length = int(value.decode("latin-1"))
                except ValueError:
                    break
                if content_length > self._max_body_bytes:
                    await _send_413(scope, send, self._max_body_bytes)
                    return

        method = str(scope.get("method", "GET")).upper()
        if method in ("GET", "HEAD", "DELETE", "OPTIONS"):
            await self._app(scope, receive, send)
            return

        # Pre-read up to max_body_bytes so inner framework `except Exception:` blocks
        # (e.g. FastAPI request parsing) cannot convert an overflow into HTTP 400.
        buffered_chunks: list[bytes] = []
        total_bytes = 0
        while True:
            message: Message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] == "http.request":
                chunk = bytes(message.get("body", b""))
                total_bytes += len(chunk)
                if total_bytes > self._max_body_bytes:
                    await _send_413(scope, send, self._max_body_bytes)
                    return
                if chunk:
                    buffered_chunks.append(chunk)
                if not message.get("more_body", False):
                    break

        replay_body = b"".join(buffered_chunks)
        sent = False

        async def replay_receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": replay_body, "more_body": False}
            return await receive()

        await self._app(scope, replay_receive, send)


__all__ = ["BodySizeLimitMiddleware"]
