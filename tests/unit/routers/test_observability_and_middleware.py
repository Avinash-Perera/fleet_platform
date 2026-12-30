"""Offline tests for /readyz, BodySizeLimitMiddleware, TrustedHost, JSON logs, and DTO config."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from fleetpulse.config import Settings
from fleetpulse.main import create_app
from fleetpulse.repositories import (
    InMemoryAsyncCacheAdapter,
    InMemoryDispatchRepository,
    InMemoryEventBroadcaster,
    InMemoryUserRepository,
)
from fleetpulse.routers.errors import PROBLEM_MEDIA_TYPE
from fleetpulse.routers.logging_middleware import JsonLogFormatter, redact_sensitive_text
from fleetpulse.routers.trace_context import TRACE_ID_HEADER, reset_user_id, set_user_id
from fleetpulse.schemas.triage_schema import IncidentSeverity, TriageReportResponse

SECRET = "obs-offline-test-secret-key-at-least-32-bytes"


def _settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "environment": "local",
        "jwt_secret_key": SECRET,
        "max_request_body_bytes": 128,
        "readiness_timeout_seconds": 0.2,
    }
    data.update(overrides)
    return Settings(**data)


def test_response_config_preserves_whitespace() -> None:
    report = TriageReportResponse(
        severity=IncidentSeverity.LOW,
        summary="  keep padding  ",
        cited_sop_ids=[],
        recommended_actions=[],
    )
    assert report.summary == "  keep padding  "


def test_json_log_formatter_redacts_secrets_and_includes_context() -> None:
    formatter = JsonLogFormatter()
    user_tok = set_user_id("u-42")
    try:
        record = logging.LogRecord(
            name="fleetpulse.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg=(
                "GET /ws/dispatch/CMB-01?ticket=supersecret123 "
                "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def password=hunter2 secret=s3cr3t"
            ),
            args=(),
            exc_info=None,
        )
        record.trace_id = "trace-xyz"
        record.authorization = "Bearer leaked-extra"
        parsed = json.loads(formatter.format(record))
    finally:
        reset_user_id(user_tok)

    assert parsed["trace_id"] == "trace-xyz"
    assert parsed["user_id"] == "u-42"
    assert "supersecret123" not in parsed["message"]
    assert "ticket=[REDACTED]" in parsed["message"]
    assert "eyJhbGciOiJIUzI1NiJ9" not in parsed["message"]
    assert "hunter2" not in parsed["message"]
    assert "s3cr3t" not in parsed["message"]
    assert "authorization" not in parsed
    assert "leaked-extra" not in json.dumps(parsed)
    assert datetime.fromisoformat(parsed["timestamp"]).tzinfo is UTC
    redacted = redact_sensitive_text("/ws?foo=1&ticket=abc&bar=2")
    assert redacted == "/ws?foo=1&ticket=[REDACTED]&bar=2"


async def test_access_log_redacts_ticket_query_param(caplog: pytest.LogCaptureFixture) -> None:
    executor = ThreadPoolExecutor(max_workers=1)
    app = create_app(
        _settings(),
        dispatch_repo=InMemoryDispatchRepository(),
        cache=InMemoryAsyncCacheAdapter(),
        broadcaster=InMemoryEventBroadcaster(),
        executor=executor,
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                with caplog.at_level(logging.INFO, logger="fleetpulse.access"):
                    resp = await client.get(
                        "/healthz?ticket=topsecret-ticket",
                        headers={TRACE_ID_HEADER: "req-1"},
                    )
                assert resp.status_code == 200
        assert "topsecret-ticket" not in caplog.text
        assert "ticket=[REDACTED]" in caplog.text
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


async def test_body_size_limit_rejects_content_length_and_chunked_stream() -> None:
    executor = ThreadPoolExecutor(max_workers=1)
    app = create_app(
        _settings(max_request_body_bytes=64),
        dispatch_repo=InMemoryDispatchRepository(),
        cache=InMemoryAsyncCacheAdapter(),
        broadcaster=InMemoryEventBroadcaster(),
        executor=executor,
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                big_content = b'{"x":"' + b"a" * 100 + b'"}'
                r_cl = await client.post(
                    "/api/v1/auth/token",
                    content=big_content,
                    headers={"content-type": "application/json", TRACE_ID_HEADER: "cl-413"},
                )
                assert r_cl.status_code == 413
                assert r_cl.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
                assert r_cl.json()["trace_id"] == "cl-413"

                async def _chunks() -> AsyncIterator[bytes]:
                    yield b'{"x":"'
                    yield b"b" * 40
                    yield b"c" * 40
                    yield b'"}'

                r_chunked = await client.post(
                    "/api/v1/auth/token",
                    content=_chunks(),
                    headers={"content-type": "application/json", TRACE_ID_HEADER: "chunk-413"},
                )
                assert r_chunked.status_code == 413
                assert r_chunked.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
                assert r_chunked.json()["trace_id"] == "chunk-413"
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


async def test_trusted_host_middleware() -> None:
    executor = ThreadPoolExecutor(max_workers=1)
    app = create_app(
        _settings(allowed_hosts=["api.fleetpulse.local"]),
        dispatch_repo=InMemoryDispatchRepository(),
        cache=InMemoryAsyncCacheAdapter(),
        broadcaster=InMemoryEventBroadcaster(),
        executor=executor,
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://evil.example.com"
            ) as bad_client:
                assert (await bad_client.get("/healthz")).status_code == 400
            async with httpx.AsyncClient(
                transport=transport, base_url="http://api.fleetpulse.local"
            ) as ok_client:
                assert (await ok_client.get("/healthz")).status_code == 200
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


async def test_readyz_healthy_and_503_on_db_or_cache_failure() -> None:
    executor = ThreadPoolExecutor(max_workers=1)
    ok_app = create_app(
        _settings(),
        dispatch_repo=InMemoryDispatchRepository(),
        user_repo=InMemoryUserRepository(),
        cache=InMemoryAsyncCacheAdapter(),
        broadcaster=InMemoryEventBroadcaster(),
        executor=executor,
    )
    try:
        async with ok_app.router.lifespan_context(ok_app):
            transport = httpx.ASGITransport(app=ok_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.get("/readyz")
                assert r.status_code == 200
                assert r.json() == {"status": "ready", "checks": {"database": "ok", "cache": "ok"}}

        # Failing cache probe -> 503 problem+json
        class DownCache(InMemoryAsyncCacheAdapter):
            async def get(self, key: str) -> str | None:
                raise RuntimeError("redis down")

        bad_cache_app = create_app(
            _settings(),
            dispatch_repo=InMemoryDispatchRepository(),
            user_repo=InMemoryUserRepository(),
            cache=DownCache(),
            broadcaster=InMemoryEventBroadcaster(),
            executor=executor,
        )
        async with bad_cache_app.router.lifespan_context(bad_cache_app):
            transport = httpx.ASGITransport(app=bad_cache_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.get("/readyz")
                assert r.status_code == 503
                assert r.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
                assert "cache" in r.json()["detail"]

        # Failing DB probe -> 503 problem+json
        class BrokenSession:
            async def __aenter__(self) -> BrokenSession:
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def execute(self, stmt: object) -> None:
                raise RuntimeError("db down")

        bad_db_app = create_app(
            _settings(),
            dispatch_repo=InMemoryDispatchRepository(),
            cache=InMemoryAsyncCacheAdapter(),
            broadcaster=InMemoryEventBroadcaster(),
            executor=executor,
            session_factory=lambda: BrokenSession(),  # type: ignore[arg-type]
        )
        async with bad_db_app.router.lifespan_context(bad_db_app):
            transport = httpx.ASGITransport(app=bad_db_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.get("/readyz")
                assert r.status_code == 503
                assert "database" in r.json()["detail"]
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
