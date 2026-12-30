"""Offline HTTP API, Unit of Work, RFC 7807 error, rate-limit, and pagination tests."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from fleetpulse.config import Settings
from fleetpulse.domain.models import DeliveryZone, Driver, UserAccount, UserRole
from fleetpulse.exceptions import ConflictError, NotFoundError
from fleetpulse.main import create_app
from fleetpulse.repositories import (
    InMemoryAsyncCacheAdapter,
    InMemoryDispatchRepository,
    InMemoryEventBroadcaster,
    InMemoryUserRepository,
)
from fleetpulse.routers.errors import PROBLEM_MEDIA_TYPE
from fleetpulse.routers.trace_context import TRACE_ID_HEADER
from fleetpulse.services import JwtAuthService

NOW = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
SECRET = "offline-api-test-secret-key-at-least-32-bytes"


def _settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "environment": "local",
        "jwt_secret_key": SECRET,
        "login_rate_limit": 5,
        "login_rate_window_seconds": 60,
        "api_rate_limit": 100,
        "api_rate_window_seconds": 60,
        "triage_rate_limit": 3,
        "optimize_max_capacity_kg": 50,
        "optimize_max_parcels": 5,
        "optimize_max_concurrency": 2,
        "optimize_timeout_seconds": 2,
    }
    data.update(overrides)
    return Settings(**data)


class ApiEnv:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or _settings()
        self.dispatch_repo = InMemoryDispatchRepository()
        self.user_repo = InMemoryUserRepository()
        self.cache = InMemoryAsyncCacheAdapter()
        self.bus = InMemoryEventBroadcaster()
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.auth = JwtAuthService(self.settings, cache=self.cache)
        self.app = create_app(
            self.settings,
            dispatch_repo=self.dispatch_repo,
            user_repo=self.user_repo,
            cache=self.cache,
            broadcaster=self.bus,
            executor=self.executor,
        )

    async def seed(self) -> None:
        await self.dispatch_repo.create_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
        await self.dispatch_repo.create_zone(DeliveryZone("KDY-01", "Kandy", "Central"))
        await self.dispatch_repo.create_driver(Driver("D-CMB", "Nimal", "CMB-01", 100.0))
        await self.dispatch_repo.create_driver(
            Driver("D-OFF", "Inactive", "CMB-01", 100.0, active=False)
        )
        await self.dispatch_repo.create_driver(Driver("D-KDY", "Saman", "KDY-01", 100.0))
        pw_hash = self.auth.hash_password("pass1234")
        await self.user_repo.create_user(
            UserAccount("u-admin", "admin@x.lk", pw_hash, UserRole.ADMIN, NOW)
        )
        await self.user_repo.create_user(
            UserAccount(
                "u-cmb",
                "cmb@x.lk",
                pw_hash,
                UserRole.DISPATCHER,
                NOW,
                assigned_zones=frozenset({"CMB-01"}),
            )
        )
        await self.user_repo.create_user(
            UserAccount(
                "u-kdy",
                "kdy@x.lk",
                pw_hash,
                UserRole.DISPATCHER,
                NOW,
                assigned_zones=frozenset({"KDY-01"}),
            )
        )
        await self.user_repo.create_user(
            UserAccount(
                "u-drv",
                "drv@x.lk",
                pw_hash,
                UserRole.DRIVER,
                NOW,
                assigned_zones=frozenset({"CMB-01"}),
            )
        )

    def close(self) -> None:
        self.executor.shutdown(wait=True, cancel_futures=True)


async def _login(client: httpx.AsyncClient, email: str, password: str = "pass1234") -> str:
    resp = await client.post("/api/v1/auth/token", json={"username": email, "password": password})
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


def _parcel_body(pid: str, zone: str = "CMB-01", **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "parcel_id": pid,
        "zone_id": zone,
        "weight_kg": 2.0,
        "delivery_fee": "100.00",
        "sla_deadline": (NOW + timedelta(hours=3)).isoformat(),
        "priority": 3,
        "currency": "LKR",
    }
    body.update(kw)
    return body


def _assert_problem(resp: httpx.Response, status: int) -> dict[str, Any]:
    assert resp.status_code == status
    assert resp.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
    data: dict[str, Any] = resp.json()
    assert set(data.keys()) == {"type", "title", "status", "detail", "trace_id"}
    assert data["status"] == status
    assert data["trace_id"] == resp.headers[TRACE_ID_HEADER]
    return data


async def test_healthz_and_trace_id_echo_and_replacement() -> None:
    env = ApiEnv()
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                ok = await client.get("/healthz", headers={TRACE_ID_HEADER: "trace-abc-123"})
                assert ok.status_code == 200
                assert ok.headers[TRACE_ID_HEADER] == "trace-abc-123"

                bad = await client.get("/healthz", headers={TRACE_ID_HEADER: "bad trace!\r\n"})
                assert bad.status_code == 200
                generated = bad.headers[TRACE_ID_HEADER]
                assert generated != "bad trace!"
                uuid.UUID(generated)  # valid UUID4 replacement
    finally:
        env.close()


async def test_docs_disabled_outside_local() -> None:
    env = ApiEnv(_settings(environment="production"))
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                assert (await client.get("/docs")).status_code == 404
                assert (await client.get("/openapi.json")).status_code == 404
    finally:
        env.close()


async def test_uow_commit_publishes_once_and_rollback_publishes_nothing() -> None:
    env = ApiEnv()
    await env.seed()
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, "cmb@x.lk")
                headers = {"Authorization": f"Bearer {token}"}
                stream = cast(AsyncGenerator[str], env.bus.subscribe("zone:CMB-01"))
                async with aclosing(stream):
                    # Committed request publishes exactly once
                    created = await client.post(
                        "/api/v1/parcels", json=_parcel_body("P-1"), headers=headers
                    )
                    assert created.status_code == 201
                    assert created.json()["status"] == "PENDING"
                    event = await anext(stream)
                    assert '"parcel_id":"P-1"' in event or '"parcel_id": "P-1"' in event

                    # Duplicate parcel (rolled back / 409) publishes nothing
                    dup = await client.post(
                        "/api/v1/parcels", json=_parcel_body("P-1"), headers=headers
                    )
                    _assert_problem(dup, 409)
                    assert env.bus.subscriber_count("zone:CMB-01") == 1
                    # Publish sentinel to confirm no stray PARCEL_CREATED was queued before it
                    await env.bus.publish("zone:CMB-01", "SENTINEL")
                    assert await anext(stream) == "SENTINEL"
    finally:
        env.close()


async def test_uow_failing_post_commit_action_still_returns_201(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = ApiEnv()
    await env.seed()

    async def boom_publish(channel: str, payload_json: str) -> None:
        raise RuntimeError("Redis offline after commit")

    env.bus.publish = boom_publish  # type: ignore[method-assign]
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, "cmb@x.lk")
                with caplog.at_level(logging.ERROR):
                    resp = await client.post(
                        "/api/v1/parcels",
                        json=_parcel_body("P-OK"),
                        headers={"Authorization": f"Bearer {token}"},
                    )
                assert resp.status_code == 201
                assert await env.dispatch_repo.get_parcel("P-OK") is not None
                assert "Redis offline after commit" in caplog.text
    finally:
        env.close()


async def test_keyset_pagination_full_traversal_and_invalid_cursor() -> None:
    env = ApiEnv()
    await env.seed()
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, "cmb@x.lk")
                headers = {"Authorization": f"Bearer {token}"}
                same_sla = (NOW + timedelta(hours=5)).isoformat()
                for pid, prio, sla in (
                    ("P-C", 5, same_sla),
                    ("P-A", 5, same_sla),
                    ("P-B", 5, same_sla),
                    ("P-D", 3, (NOW + timedelta(hours=1)).isoformat()),
                    ("P-E", 3, (NOW + timedelta(hours=2)).isoformat()),
                ):
                    r = await client.post(
                        "/api/v1/parcels",
                        json=_parcel_body(pid, priority=prio, sla_deadline=sla),
                        headers=headers,
                    )
                    assert r.status_code == 201

                seen: list[str] = []
                cursor: str | None = None
                pages = 0
                while True:
                    params: dict[str, Any] = {"limit": 2}
                    if cursor is not None:
                        params["cursor"] = cursor
                    resp = await client.get(
                        "/api/v1/zones/CMB-01/parcels", params=params, headers=headers
                    )
                    assert resp.status_code == 200
                    body = resp.json()
                    seen.extend(item["parcel_id"] for item in body["items"])
                    pages += 1
                    if not body["has_more"]:
                        assert body["next_cursor"] is None
                        break
                    cursor = body["next_cursor"]
                    assert cursor is not None

                assert pages == 3
                assert seen == ["P-A", "P-B", "P-C", "P-D", "P-E"]

                bad_cursor = await client.get(
                    "/api/v1/zones/CMB-01/parcels",
                    params={"cursor": "tampered"},
                    headers=headers,
                )
                _assert_problem(bad_cursor, 400)
    finally:
        env.close()


async def test_404_hiding_missing_and_forbidden_have_identical_bodies() -> None:
    env = ApiEnv()
    await env.seed()
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                cmb_tok = await _login(client, "cmb@x.lk")
                kdy_tok = await _login(client, "kdy@x.lk")
                await client.post(
                    "/api/v1/parcels",
                    json=_parcel_body("P-SECRET", zone="CMB-01"),
                    headers={"Authorization": f"Bearer {cmb_tok}"},
                )
                headers = {"Authorization": f"Bearer {kdy_tok}", TRACE_ID_HEADER: "same-trace"}
                missing = _assert_problem(
                    await client.get("/api/v1/parcels/DOES-NOT-EXIST", headers=headers), 404
                )
                forbidden = _assert_problem(
                    await client.get("/api/v1/parcels/P-SECRET", headers=headers), 404
                )
                assert missing == forbidden

                missing_d = _assert_problem(
                    await client.get("/api/v1/parcels/DOES-NOT-EXIST/details", headers=headers), 404
                )
                forbidden_d = _assert_problem(
                    await client.get("/api/v1/parcels/P-SECRET/details", headers=headers), 404
                )
                assert missing_d == forbidden_d
    finally:
        env.close()


async def test_rfc7807_matrix_401_403_404_409_422_429_500() -> None:
    env = ApiEnv(_settings(login_rate_limit=2, optimize_max_capacity_kg=50))
    await env.seed()

    @env.app.get("/_boom")
    async def boom() -> None:
        raise RuntimeError("secret stack info")

    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 401 with WWW-Authenticate
                r401 = await client.get("/api/v1/auth/me")
                _assert_problem(r401, 401)
                assert r401.headers["www-authenticate"] == "Bearer"

                # 429 on login after N attempts with Retry-After
                await client.post(
                    "/api/v1/auth/token", json={"username": "admin@x.lk", "password": "bad"}
                )
                admin_tok = await _login(client, "admin@x.lk")
                r429 = await client.post(
                    "/api/v1/auth/token", json={"username": "admin@x.lk", "password": "bad"}
                )
                _assert_problem(r429, 429)
                assert int(r429.headers["retry-after"]) >= 1

                headers = {"Authorization": f"Bearer {admin_tok}"}
                kdy_tok = await _login(client, "kdy@x.lk")

                # 403 cross-zone create
                r403 = await client.post(
                    "/api/v1/parcels",
                    json=_parcel_body("P-X", zone="CMB-01"),
                    headers={"Authorization": f"Bearer {kdy_tok}"},
                )
                _assert_problem(r403, 403)

                # 404 unknown zone on create
                r404 = await client.post(
                    "/api/v1/parcels",
                    json=_parcel_body("P-Z", zone="NO-ZONE"),
                    headers=headers,
                )
                _assert_problem(r404, 404)

                # 409 inactive driver on claim, 404 unknown driver
                r409 = await client.post(
                    "/api/v1/zones/CMB-01/claim",
                    json={"driver_id": "D-OFF"},
                    headers=headers,
                )
                _assert_problem(r409, 409)
                r404_drv = await client.post(
                    "/api/v1/zones/CMB-01/claim",
                    json={"driver_id": "NO-DRV"},
                    headers=headers,
                )
                _assert_problem(r404_drv, 404)

                # 422 optimize capacity cap
                r422 = await client.post(
                    "/api/v1/optimize/payload",
                    json={"zone_id": "CMB-01", "max_capacity_kg": 999},
                    headers=headers,
                )
                _assert_problem(r422, 422)

                # 500 hides internal details
                r500 = await client.get("/_boom")
                body500 = _assert_problem(r500, 500)
                assert "secret stack info" not in body500["detail"]

                # Logout revokes jti
                out = await client.post("/api/v1/auth/logout", headers=headers)
                assert out.status_code == 204
                after_logout = await client.get("/api/v1/auth/me", headers=headers)
                _assert_problem(after_logout, 401)
    finally:
        env.close()


async def test_claim_200_and_204_and_pending_summary() -> None:
    env = ApiEnv()
    await env.seed()
    try:
        async with env.app.router.lifespan_context(env.app):
            transport = httpx.ASGITransport(app=env.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok = await _login(client, "cmb@x.lk")
                headers = {"Authorization": f"Bearer {tok}"}
                empty = await client.post(
                    "/api/v1/zones/CMB-01/claim", json={"driver_id": "D-CMB"}, headers=headers
                )
                assert empty.status_code == 204

                await client.post("/api/v1/parcels", json=_parcel_body("P-1"), headers=headers)
                pending = await client.get("/api/v1/zones/pending", headers=headers)
                assert pending.status_code == 200
                assert [z["zone"]["zone_id"] for z in pending.json()] == ["CMB-01"]

                claimed = await client.post(
                    "/api/v1/zones/CMB-01/claim", json={"driver_id": "D-CMB"}, headers=headers
                )
                assert claimed.status_code == 200
                assert claimed.json()["status"] == "ASSIGNED"
                assert claimed.json()["assigned_driver_id"] == "D-CMB"
    finally:
        env.close()


async def test_seed_dev_data_is_idempotent() -> None:
    import importlib.util
    import sys

    seed_path = Path(__file__).resolve().parents[3] / "scripts" / "seed_dev_data.py"
    spec = importlib.util.spec_from_file_location("seed_dev_data", seed_path)
    assert spec is not None
    assert spec.loader is not None
    seed_dev_data = importlib.util.module_from_spec(spec)
    sys.modules["seed_dev_data"] = seed_dev_data
    spec.loader.exec_module(seed_dev_data)

    dispatch_repo = InMemoryDispatchRepository()
    user_repo = InMemoryUserRepository()
    auth = JwtAuthService(_settings())

    first = await seed_dev_data.seed_data(dispatch_repo, user_repo, auth)
    assert len(first.created) == 11  # 2 zones + 4 drivers + 5 users
    assert first.existing == []

    second = await seed_dev_data.seed_data(dispatch_repo, user_repo, auth)
    assert second.created == []
    assert len(second.existing) == 11

    # Smoke-check repo error types
    with pytest.raises(NotFoundError):
        await dispatch_repo.claim_next_parcel_for_zone("MISSING", "DRV-CMB-01")
    with pytest.raises(ConflictError):
        await dispatch_repo.claim_next_parcel_for_zone("CMB-01", "DRV-KDY-01")


async def test_uow_session_commit_and_rollback_with_failing_post_commit() -> None:
    events: list[str] = []

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
            return None

        async def commit(self) -> None:
            events.append("commit")

        async def rollback(self) -> None:
            events.append("rollback")

    def fake_session_factory() -> FakeSession:
        return FakeSession()

    settings = _settings()
    dispatch_repo = InMemoryDispatchRepository()
    user_repo = InMemoryUserRepository()
    cache = InMemoryAsyncCacheAdapter()
    bus = InMemoryEventBroadcaster()
    executor = ThreadPoolExecutor(max_workers=1)
    auth = JwtAuthService(settings, cache=cache)

    await dispatch_repo.create_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
    await dispatch_repo.create_driver(Driver("D-CMB", "Nimal", "CMB-01", 100.0))
    await dispatch_repo.create_driver(Driver("D-OFF", "Off", "CMB-01", 100.0, active=False))
    pw = auth.hash_password("pass1234")
    await user_repo.create_user(
        UserAccount(
            "u-cmb",
            "cmb@x.lk",
            pw,
            UserRole.DISPATCHER,
            NOW,
            assigned_zones=frozenset({"CMB-01"}),
        )
    )

    app = create_app(
        settings,
        dispatch_repo=dispatch_repo,
        user_repo=user_repo,
        cache=cache,
        broadcaster=bus,
        executor=executor,
        session_factory=fake_session_factory,  # type: ignore[arg-type]
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok = await _login(client, "cmb@x.lk")
                headers = {"Authorization": f"Bearer {tok}"}
                events.clear()
                created = await client.post(
                    "/api/v1/parcels", json=_parcel_body("P-CLAIM"), headers=headers
                )
                assert created.status_code == 201
                assert events == ["commit"]

                async def boom_publish(channel: str, payload_json: str) -> None:
                    events.append("publish_failed")
                    raise RuntimeError("redis down")

                bus.publish = boom_publish  # type: ignore[method-assign]
                events.clear()
                claimed = await client.post(
                    "/api/v1/zones/CMB-01/claim", json={"driver_id": "D-CMB"}, headers=headers
                )
                assert claimed.status_code == 200
                assert claimed.json()["status"] == "ASSIGNED"
                assert events == ["commit", "publish_failed"]

                events.clear()
                failed = await client.post(
                    "/api/v1/zones/CMB-01/claim", json={"driver_id": "D-OFF"}, headers=headers
                )
                _assert_problem(failed, 409)
                assert events == ["rollback"]
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
