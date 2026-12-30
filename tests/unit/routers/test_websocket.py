"""Offline WebSocket ticket auth, ABAC, backpressure, heartbeat, cap, and origin tests."""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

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
from fleetpulse.routers.ws_router import (
    WS_CLOSE_FORBIDDEN,
    WS_CLOSE_SLOW_CONSUMER,
    WS_CLOSE_TOO_MANY_CONNECTIONS,
    WS_CLOSE_UNAUTHORIZED,
)
from fleetpulse.services import JwtAuthService

NOW = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)


def _settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "environment": "local",
        "jwt_secret_key": "ws-offline-test-secret-key-at-least-32-bytes",
        "ws_heartbeat_seconds": 10.0,
        "ws_max_queue_size": 64,
        "ws_max_connections_per_user": 5,
    }
    data.update(overrides)
    return Settings(**data)


def _setup_app(
    settings: Settings | None = None,
) -> tuple[
    TestClient,
    InMemoryDispatchRepository,
    InMemoryUserRepository,
    InMemoryAsyncCacheAdapter,
    InMemoryEventBroadcaster,
    ThreadPoolExecutor,
]:
    resolved = settings or _settings()
    dispatch_repo = InMemoryDispatchRepository()
    user_repo = InMemoryUserRepository()
    cache = InMemoryAsyncCacheAdapter()
    bus = InMemoryEventBroadcaster()
    executor = ThreadPoolExecutor(max_workers=1)
    auth = JwtAuthService(resolved, cache=cache)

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
        resolved,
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


def _wait_unsubscribed(bus: InMemoryEventBroadcaster, channel: str = "zone:CMB-01") -> None:
    deadline = time.monotonic() + 1.0
    while bus.subscriber_count(channel) > 0 and time.monotonic() < deadline:
        time.sleep(0.005)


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
                _wait_unsubscribed(bus)
            assert bus.subscriber_count("zone:CMB-01") == 0
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_reused_ticket_gets_4401() -> None:
    client, _, _, _, bus, executor = _setup_app()
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}") as ws:
                ws.close()
                _wait_unsubscribed(bus)
            with (
                pytest.raises(WebSocketDisconnect) as exc_info,
                client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}"),
            ):
                pass
            assert exc_info.value.code == WS_CLOSE_UNAUTHORIZED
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
            assert exc_zone.value.code == WS_CLOSE_FORBIDDEN

            with (
                pytest.raises(WebSocketDisconnect) as exc_bad,
                client.websocket_connect("/ws/dispatch/CMB-01?ticket=bogus"),
            ):
                pass
            assert exc_bad.value.code == WS_CLOSE_UNAUTHORIZED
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
            assert exc_info.value.code == WS_CLOSE_UNAUTHORIZED
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_origin_check_rejects_disallowed_origin() -> None:
    client, _, _, _, bus, executor = _setup_app(
        _settings(cors_allow_origins=["https://dispatch.fleetpulse.lk"])
    )
    try:
        with client:
            tok = _token(client)
            bad_ticket = _ticket(client, tok)
            with (
                pytest.raises(WebSocketDisconnect) as exc_info,
                client.websocket_connect(
                    f"/ws/dispatch/CMB-01?ticket={bad_ticket}",
                    headers={"origin": "https://evil.example.com"},
                ),
            ):
                pass
            assert exc_info.value.code == WS_CLOSE_FORBIDDEN

            good_ticket = _ticket(client, tok)
            with client.websocket_connect(
                f"/ws/dispatch/CMB-01?ticket={good_ticket}",
                headers={"origin": "https://dispatch.fleetpulse.lk"},
            ) as ws:
                ws.close()
                _wait_unsubscribed(bus)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_per_user_connection_cap_returns_4429_and_releases_slot() -> None:
    client, _, _, _, bus, executor = _setup_app(_settings(ws_max_connections_per_user=1))
    try:
        with client:
            tok = _token(client)
            t1 = _ticket(client, tok)
            t2 = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={t1}") as ws1:
                with (
                    pytest.raises(WebSocketDisconnect) as exc_cap,
                    client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={t2}"),
                ):
                    pass
                assert exc_cap.value.code == WS_CLOSE_TOO_MANY_CONNECTIONS
                ws1.close()
                _wait_unsubscribed(bus)

            # Slot released after disconnect
            t3 = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={t3}") as ws3:
                ws3.close()
                _wait_unsubscribed(bus)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_heartbeat_and_mid_connection_revocation_closes_4401() -> None:
    client, _, _, _, bus, executor = _setup_app(_settings(ws_heartbeat_seconds=0.05))
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}") as ws:
                hb = ws.receive_json()
                assert hb == {
                    "event_type": "HEARTBEAT",
                    "zone_id": "CMB-01",
                    "schema_version": 1,
                }
                # Revoke token mid-connection -> next heartbeat closes with 4401
                assert (
                    client.post(
                        "/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok}"}
                    ).status_code
                    == 204
                )
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws.receive_json()
                assert exc_info.value.code == WS_CLOSE_UNAUTHORIZED
                _wait_unsubscribed(bus)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_ws_slow_consumer_queue_overflow_closes_4408() -> None:
    client, _, _, _, bus, executor = _setup_app(_settings(ws_max_queue_size=1))
    try:
        with client:
            tok = _token(client)
            ticket = _ticket(client, tok)
            with client.websocket_connect(f"/ws/dispatch/CMB-01?ticket={ticket}") as ws:
                assert bus.subscriber_count("zone:CMB-01") == 1
                # Flood synchronously so bounded queue (size=1) overflows before sender drains.
                for i in range(50):
                    asyncio.run(
                        bus.publish(
                            "zone:CMB-01",
                            json.dumps({"event_type": "BURST", "n": i}),
                        )
                    )
                disconnect_code: int | None = None
                try:
                    for _ in range(60):
                        ws.receive_json()
                except WebSocketDisconnect as exc:
                    disconnect_code = exc.code
                assert disconnect_code == WS_CLOSE_SLOW_CONSUMER
                _wait_unsubscribed(bus)
            assert bus.subscriber_count("zone:CMB-01") == 0
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
