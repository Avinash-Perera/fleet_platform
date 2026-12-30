"""Offline tests for `Idempotency-Key` replay, mismatch, in-flight, and rollback cleanup."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from fleetpulse.config import Settings
from fleetpulse.domain.models import DeliveryZone, Driver, UserAccount, UserRole
from fleetpulse.main import create_app
from fleetpulse.repositories import (
    InMemoryAsyncCacheAdapter,
    InMemoryDispatchRepository,
    InMemoryEventBroadcaster,
    InMemoryUserRepository,
)
from fleetpulse.routers.errors import PROBLEM_MEDIA_TYPE
from fleetpulse.services import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    IdempotencyService,
    JwtAuthService,
)

NOW = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
SETTINGS = Settings(
    environment="local",
    jwt_secret_key="idem-offline-test-secret-key-at-least-32-bytes",
    idempotency_ttl_seconds=3600,
)


def _parcel_body(pid: str, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "parcel_id": pid,
        "zone_id": "CMB-01",
        "weight_kg": 2.0,
        "delivery_fee": "150.00",
        "sla_deadline": (NOW + timedelta(hours=3)).isoformat(),
        "priority": 4,
        "currency": "LKR",
    }
    body.update(kw)
    return body


async def _make_env() -> tuple[
    Any,
    InMemoryDispatchRepository,
    InMemoryAsyncCacheAdapter,
    ThreadPoolExecutor,
]:
    dispatch_repo = InMemoryDispatchRepository()
    user_repo = InMemoryUserRepository()
    cache = InMemoryAsyncCacheAdapter()
    bus = InMemoryEventBroadcaster()
    executor = ThreadPoolExecutor(max_workers=1)
    auth = JwtAuthService(SETTINGS, cache=cache)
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
        SETTINGS,
        dispatch_repo=dispatch_repo,
        user_repo=user_repo,
        cache=cache,
        broadcaster=bus,
        executor=executor,
    )
    return app, dispatch_repo, cache, executor


async def test_create_parcel_idempotency_replay_mismatch_and_invalid_key() -> None:
    app, _, _, executor = await _make_env()
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok = (
                    await client.post(
                        "/api/v1/auth/token", json={"username": "cmb@x.lk", "password": "pass1234"}
                    )
                ).json()["access_token"]
                headers = {"Authorization": f"Bearer {tok}", IDEMPOTENCY_HEADER: "key-create-1"}

                first = await client.post(
                    "/api/v1/parcels", json=_parcel_body("P-IDEM-1"), headers=headers
                )
                assert first.status_code == 201
                assert IDEMPOTENT_REPLAYED_HEADER not in first.headers

                replay = await client.post(
                    "/api/v1/parcels", json=_parcel_body("P-IDEM-1"), headers=headers
                )
                assert replay.status_code == 201
                assert replay.headers[IDEMPOTENT_REPLAYED_HEADER] == "true"
                assert replay.json() == first.json()

                # Same key, different payload -> 409 Conflict
                mismatch = await client.post(
                    "/api/v1/parcels", json=_parcel_body("P-IDEM-2"), headers=headers
                )
                assert mismatch.status_code == 409
                assert mismatch.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)

                # Invalid key format (whitespace) -> 400 Bad Request
                bad = await client.post(
                    "/api/v1/parcels",
                    json=_parcel_body("P-IDEM-3"),
                    headers={"Authorization": f"Bearer {tok}", IDEMPOTENCY_HEADER: "bad key"},
                )
                assert bad.status_code == 400
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


async def test_claim_idempotency_claims_only_once_and_rollback_allows_retry() -> None:
    app, repo, cache, executor = await _make_env()
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                tok = (
                    await client.post(
                        "/api/v1/auth/token", json={"username": "cmb@x.lk", "password": "pass1234"}
                    )
                ).json()["access_token"]
                auth_h = {"Authorization": f"Bearer {tok}"}

                await client.post("/api/v1/parcels", json=_parcel_body("P-1"), headers=auth_h)
                await client.post("/api/v1/parcels", json=_parcel_body("P-2"), headers=auth_h)

                # Failed claim (inactive driver -> 409) clears IN_FLIGHT lock so retry succeeds.
                retry_key = "key-claim-retry"
                failed = await client.post(
                    "/api/v1/zones/CMB-01/claim",
                    json={"driver_id": "D-OFF"},
                    headers={**auth_h, IDEMPOTENCY_HEADER: retry_key},
                )
                assert failed.status_code == 409
                # Lock was aborted, so the same key with valid payload is now accepted.
                first_claim = await client.post(
                    "/api/v1/zones/CMB-01/claim",
                    json={"driver_id": "D-CMB"},
                    headers={**auth_h, IDEMPOTENCY_HEADER: retry_key},
                )
                assert first_claim.status_code == 200
                replay = await client.post(
                    "/api/v1/zones/CMB-01/claim",
                    json={"driver_id": "D-CMB"},
                    headers={**auth_h, IDEMPOTENCY_HEADER: retry_key},
                )
                assert replay.status_code == 200
                assert replay.headers[IDEMPOTENT_REPLAYED_HEADER] == "true"
                assert replay.json() == first_claim.json()
                # Only 1 of the 2 parcels was claimed.
                assert len(await repo.list_pending_parcels("CMB-01")) == 1

                # Manually simulate an IN_FLIGHT lock -> 409 Conflict
                in_flight_key = IdempotencyService.build_key(
                    "u-cmb", "POST", "/api/v1/parcels", "key-busy"
                )
                from fleetpulse.services import hash_request_payload

                body = _parcel_body("P-BUSY")
                await cache.put(
                    in_flight_key,
                    json.dumps(
                        {
                            "request_sha256": hash_request_payload(body),
                            "state": "IN_FLIGHT",
                            "status_code": None,
                            "response_body": None,
                        }
                    ),
                )
                busy = await client.post(
                    "/api/v1/parcels",
                    json=body,
                    headers={**auth_h, IDEMPOTENCY_HEADER: "key-busy"},
                )
                assert busy.status_code == 409
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
