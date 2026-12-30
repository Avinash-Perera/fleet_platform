"""Offline WebSocket ticket authentication, ABAC, replay, and broadcast tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from fleetpulse.config import Settings
from fleetpulse.domain.models import DeliveryZone, Driver, UserAccount, UserRole
from fleetpulse.main import create_app
from fleetpulse.repositories import (
    InMemoryAsyncCacheAdapter,
    InMemoryDispatchRepository,
    InMemoryEventBroadcaster,
    InMemoryUserRepository,
)
from fleetpulse.services import JwtAuthService

NOW = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
SETTINGS = Settings(
    environment="local",
    jwt_secret_key="ws-offline-test-secret-key-at-least-32-bytes",
)


def _setup_app() -> tuple[
    TestClient,
    InMemoryDispatchRepository,
    InMemoryUserRepository,
    InMemoryAsyncCacheAdapter,
    InMemoryEventBroadcaster,
    ThreadPoolExecutor,
]:
    import asyncio

    dispatch_repo = InMemoryDispatchRepository()
    user_repo = InMemoryUserRepository()
    cache = InMemoryAsyncCacheAdapter()
    bus = InMemoryEventBroadcaster()
    executor = ThreadPoolExecutor(max_workers=1)
    auth = JwtAuthService(SETTINGS, cache=cache)

    async def _seed() -> None:
        await dispatch_repo.create_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
        await dispatch_repo.create_zone(DeliveryZone("KDY-01", "Kandy", "Central"))
        await dispatch_repo.create_driver(Driver("D-CMB", "Nimal", "CMB-01", 100.0))
        pw = auth.hash_password("secret")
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

    asyncio.run(_seed())
    app = create_app(
        SETTINGS,
        dispatch_repo=dispatch_repo,
        user_repo=user_repo,
        cache=cache,
        broadcaster=bus,
        executor=executor,
    )
    return TestClient(app), dispatch_repo, user_repo, cache, bus, executor


def _token(client: TestClient, email: str = "cmb@x.lk") -> str:
    resp = client.post("/api/v1/auth/token", json={"username": email, "password": "secret"})
    assert resp.status_code == 200
    return str(resp.json()["access_token"])


def _ticket(client: TestClient, token: str) -> str:
    resp = client.post("/api/v1/auth/ws-ticket", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["expires_in"] == 30
    return str(resp.json()["ticket"])


def test_ws_valid_ticket_receives_broadcast_and_cleans_up() -> None:
    client, _, _, _, bus, executor = _setup_app()
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}") as ws:
                assert bus.subscriber_count("zone:CMB-01") == 1
                resp = client.post(
                    "/api/v1/parcels",
                    json={
                        "parcel_id": "P-WS-1",
                        "zone_id": "CMB-01",
                        "weight_kg": 1.5,
                        "delivery_fee": "250.00",
                        "sla_deadline": (NOW + timedelta(hours=2)).isoformat(),
                        "priority": 4,
                        "currency": "LKR",
                    },
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert resp.status_code == 201
                event = ws.receive_json()
                assert event["event_type"] == "PARCEL_CREATED"
                assert event["parcel_id"] == "P-WS-1"
                assert event["zone_id"] == "CMB-01"
                assert event["schema_version"] == 1
                ws.close()
                # Wait for server-side teardown before TestClient cancels its anyio scope.
                import time

                deadline = time.monotonic() + 1.0
                while bus.subscriber_count("zone:CMB-01") > 0 and time.monotonic() < deadline:
                    time.sleep(0.005)
            assert bus.subscriber_count("zone:CMB-01") == 0
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_reused_ticket_gets_4401() -> None:
    client, _, _, _, _, executor = _setup_app()
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}"):
                pass
            with (
                pytest.raises(WebSocketDisconnect) as exc_info,
                client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}"),
            ):
                pass
            assert exc_info.value.code == 4401
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_wrong_zone_gets_4403_and_invalid_ticket_gets_4401() -> None:
    client, _, _, _, _, executor = _setup_app()
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            with (
                pytest.raises(WebSocketDisconnect) as exc_zone,
                client.websocket_connect(f"/ws/dispatch/KDY-01?ticket={ticket}"),
            ):
                pass
            assert exc_zone.value.code == 4403

            with (
                pytest.raises(WebSocketDisconnect) as exc_bad,
                client.websocket_connect("/ws/dispatch/CMB-01?ticket=bogus"),
            ):
                pass
            assert exc_bad.value.code == 4401
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_ticket_rejected_after_logout() -> None:
    client, _, _, _, _, executor = _setup_app()
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            assert (
                client.post(
                    "/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok}"}
                ).status_code
                == 204
            )
            with (
                pytest.raises(WebSocketDisconnect) as exc_info,
                client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}"),
            ):
                pass
            assert exc_info.value.code == 4401
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
