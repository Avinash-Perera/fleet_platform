"""Offline orchestration tests for DispatchService and OptimizationService."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast

import pytest

from fleetpulse.domain.models import AuthenticatedUser, DeliveryZone, Driver, Parcel, UserRole
from fleetpulse.exceptions import (
    AuthorizationError,
    NotFoundError,
    OptimizationTimeoutError,
)
from fleetpulse.repositories import (
    InMemoryAsyncCacheAdapter,
    InMemoryDispatchRepository,
    InMemoryEventBroadcaster,
)
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    CreateParcelRequest,
    DispatchWsEvent,
)
from fleetpulse.schemas.optimize_schema import PayloadOptimizeRequest
from fleetpulse.services import (
    AuthorizationPolicy,
    DispatchService,
    OptimizationLimitError,
    OptimizationService,
    PostCommitActions,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ADMIN = AuthenticatedUser("admin", UserRole.ADMIN)
CMB = AuthenticatedUser("cmb", UserRole.DISPATCHER, frozenset({"CMB-01"}))
KDY = AuthenticatedUser("kdy", UserRole.DISPATCHER, frozenset({"KDY-01"}))


def _create(pid: str, zone: str = "CMB-01", **kw: object) -> CreateParcelRequest:
    data: dict[str, object] = {
        "parcel_id": pid,
        "zone_id": zone,
        "weight_kg": 2.0,
        "delivery_fee": "100.00",
        "sla_deadline": NOW + timedelta(hours=4),
        "priority": 1,
    }
    return CreateParcelRequest.model_validate({**data, **kw})


class Env:
    def __init__(self) -> None:
        self.repo = InMemoryDispatchRepository()
        self.repo.add_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
        self.repo.add_zone(DeliveryZone("KDY-01", "Kandy", "Central"))
        self.repo.add_driver(Driver("D1", "Nimal", "CMB-01", 100.0))
        self.cache = InMemoryAsyncCacheAdapter()
        self.bus = InMemoryEventBroadcaster()
        self.policy = AuthorizationPolicy()
        self.svc = DispatchService(self.repo, self.cache, self.bus, self.policy, clock=lambda: NOW)

    async def create(
        self, actor: AuthenticatedUser, req: CreateParcelRequest, *, commit: bool = True
    ) -> object:
        post_commit = PostCommitActions()
        record = await self.svc.create_parcel(actor, req, post_commit)
        if commit:
            await post_commit.run()
        return record


@pytest.fixture
def env() -> Env:
    return Env()


async def test_create_parcel_defers_cache_and_broadcast_until_post_commit(env: Env) -> None:
    stream = cast(AsyncGenerator[str], env.bus.subscribe("zone:CMB-01"))
    async with aclosing(stream):
        post_commit = PostCommitActions()
        created = await env.svc.create_parcel(CMB, _create("P1"), post_commit)
        assert await env.repo.get_parcel("P1") == created.parcel
        # Before commit: nothing cached or published yet.
        assert await env.cache.get("parcel:P1") is None
        assert len(post_commit) == 2

        waiter = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        await post_commit.run()
        event = DispatchWsEvent.model_validate_json(await asyncio.wait_for(waiter, 1))
    assert await env.cache.get("parcel:P1") is not None
    assert (event.event_type, event.zone_id, event.parcel_id) == ("PARCEL_CREATED", "CMB-01", "P1")
    assert event.schema_version == 1
    assert len(event.event_id) == 32


async def test_create_parcel_cross_zone_blocked_and_side_effect_free(env: Env) -> None:
    post_commit = PostCommitActions()
    with pytest.raises(AuthorizationError):
        await env.svc.create_parcel(KDY, _create("P1"), post_commit)
    assert await env.repo.get_parcel("P1") is None
    assert await env.cache.get("parcel:P1") is None
    assert len(post_commit) == 0


async def test_get_parcel_cache_hit_still_enforces_abac_and_hides_as_not_found(env: Env) -> None:
    await env.create(CMB, _create("P1"))
    assert await env.cache.get("parcel:P1") is not None
    first = await env.svc.get_parcel(CMB, "P1")
    assert await env.svc.get_parcel(CMB, "P1") == first  # served from cache
    with pytest.raises(NotFoundError):
        await env.svc.get_parcel(KDY, "P1")


async def test_get_parcel_miss_backfill_and_corrupt_cache(env: Env) -> None:
    with pytest.raises(NotFoundError):
        await env.svc.get_parcel(ADMIN, "nope")
    await env.create(ADMIN, _create("P2"))
    await env.cache.delete("parcel:P2")
    assert (await env.svc.get_parcel(CMB, "P2")).parcel.parcel_id == "P2"
    assert await env.cache.get("parcel:P2") is not None  # backfilled
    await env.cache.put("parcel:P2", "{corrupt")
    assert (await env.svc.get_parcel(CMB, "P2")).parcel.parcel_id == "P2"
    with pytest.raises(NotFoundError):
        await env.svc.get_parcel(KDY, "P2")


async def test_get_parcel_details_hides_unauthorized_as_not_found(env: Env) -> None:
    await env.create(ADMIN, _create("P1"))
    details = await env.svc.get_parcel_details(CMB, "P1")
    assert details.zone.zone_id == "CMB-01"
    with pytest.raises(NotFoundError):
        await env.svc.get_parcel_details(CMB, "missing")
    with pytest.raises(NotFoundError):
        await env.svc.get_parcel_details(KDY, "P1")


async def test_claim_picks_priority_then_sla_records_command_and_broadcasts(env: Env) -> None:
    await env.create(CMB, _create("LOW", priority=1))
    await env.create(CMB, _create("LATE", priority=5, sla_deadline=NOW + timedelta(hours=9)))
    await env.create(CMB, _create("SOON", priority=5, sla_deadline=NOW + timedelta(hours=2)))
    stream = cast(AsyncGenerator[str], env.bus.subscribe("zone:CMB-01"))
    async with aclosing(stream):
        post_commit = PostCommitActions()
        claimed = await env.svc.claim_next_parcel(
            CMB, "CMB-01", ClaimParcelRequest(driver_id="D1"), post_commit
        )
        # Cache is not invalidated until commit finishes.
        assert await env.cache.get("parcel:SOON") is not None
        waiter = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        await post_commit.run()
        event = DispatchWsEvent.model_validate_json(await asyncio.wait_for(waiter, 1))
    assert claimed is not None
    assert claimed.parcel.parcel_id == "SOON"
    assert claimed.status == "ASSIGNED"
    assert claimed.assigned_driver_id == "D1"
    (cmd,) = env.repo.commands
    assert (cmd.action, cmd.parcel_id, cmd.driver_id) == ("ASSIGN", "SOON", "D1")
    assert cmd.reason == "claimed_by:cmb"
    assert cmd.command_id.startswith("CMD-")
    assert await env.cache.get("parcel:SOON") is None
    assert (event.event_type, event.driver_id) == ("PARCEL_ASSIGNED", "D1")


async def test_claim_empty_zone_and_cross_zone(env: Env) -> None:
    post_commit = PostCommitActions()
    assert (
        await env.svc.claim_next_parcel(
            CMB, "CMB-01", ClaimParcelRequest(driver_id="D1"), post_commit
        )
        is None
    )
    assert env.repo.commands == ()
    assert len(post_commit) == 0
    with pytest.raises(AuthorizationError):
        await env.svc.claim_next_parcel(
            KDY, "CMB-01", ClaimParcelRequest(driver_id="D1"), post_commit
        )


async def test_concurrent_claims_never_double_assign(env: Env) -> None:
    for i in range(5):
        await env.create(ADMIN, _create(f"P{i}"))
    results = await asyncio.gather(
        *(
            env.svc.claim_next_parcel(
                CMB, "CMB-01", ClaimParcelRequest(driver_id="D1"), PostCommitActions()
            )
            for _ in range(10)
        )
    )
    ids = [r.parcel.parcel_id for r in results if r is not None]
    assert len(ids) == len(set(ids)) == 5


async def test_list_zones_with_pending_scoping(env: Env) -> None:
    await env.create(ADMIN, _create("C1"))
    await env.create(ADMIN, _create("K1", zone="KDY-01"))
    all_zones = await env.svc.list_zones_with_pending(ADMIN)
    assert {s.zone.zone_id for s in all_zones} == {"CMB-01", "KDY-01"}
    mine = await env.svc.list_zones_with_pending(CMB)
    assert [s.zone.zone_id for s in mine] == ["CMB-01"]
    analyst = AuthenticatedUser("an", UserRole.ANALYST)
    assert len(await env.svc.list_zones_with_pending(analyst)) == 2
    with pytest.raises(AuthorizationError):
        await env.svc.list_zones_with_pending(AuthenticatedUser("d", UserRole.DRIVER))


async def test_optimization_runs_off_loop_and_is_optimal(env: Env) -> None:
    seen: list[int] = []

    class SpyExecutor(ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):  # type: ignore[no-untyped-def]
            def wrapped(*a, **k):  # type: ignore[no-untyped-def]
                seen.append(threading.get_ident())
                return fn(*a, **k)

            return super().submit(wrapped, *args, **kwargs)

    await env.create(ADMIN, _create("A", weight_kg=5.0, delivery_fee="60"))
    await env.create(ADMIN, _create("B", weight_kg=4.0, delivery_fee="50"))
    await env.create(ADMIN, _create("C", weight_kg=6.0, delivery_fee="70"))
    request = PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=10.0)
    with SpyExecutor(max_workers=1) as pool:
        res = await OptimizationService(env.repo, env.policy, pool).optimize_zone_payload(
            CMB, request
        )
    assert seen
    assert seen[0] != threading.get_ident()
    assert sorted(res.selected_parcel_ids) == ["B", "C"]
    assert res.total_revenue == Decimal("120")
    assert res.total_weight_kg == 10.0
    assert res.currency == "LKR"
    default = await OptimizationService(env.repo, env.policy).optimize_zone_payload(ADMIN, request)
    assert default == res


async def test_optimization_caps_currency_and_timeout(env: Env) -> None:
    await env.create(ADMIN, _create("P1", weight_kg=2.0, currency="LKR"))
    await env.create(ADMIN, _create("P2", weight_kg=2.0, currency="LKR"))
    service = OptimizationService(env.repo, env.policy, max_capacity_kg=50.0, max_parcels=1)
    with pytest.raises(OptimizationLimitError):
        await service.optimize_zone_payload(
            CMB, PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=51.0)
        )
    with pytest.raises(OptimizationLimitError):
        await service.optimize_zone_payload(
            CMB, PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=10.0)
        )

    await env.create(ADMIN, _create("P3", weight_kg=2.0, currency="USD"))
    mixed_svc = OptimizationService(env.repo, env.policy, max_parcels=10)
    with pytest.raises(OptimizationLimitError):
        await mixed_svc.optimize_zone_payload(
            CMB, PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=10.0)
        )

    class SlowExecutor(ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):  # type: ignore[no-untyped-def]
            def slow(*a, **k):  # type: ignore[no-untyped-def]
                time.sleep(0.2)
                return fn(*a, **k)

            return super().submit(slow, *args, **kwargs)

    await env.repo.create_parcel(
        Parcel(
            parcel_id="K1",
            zone_id="KDY-01",
            weight_kg=2.0,
            delivery_fee=Decimal("10"),
            sla_deadline=NOW + timedelta(hours=1),
        )
    )
    with SlowExecutor(max_workers=1) as pool:
        slow_svc = OptimizationService(env.repo, env.policy, pool, timeout_seconds=0.03)
        with pytest.raises(OptimizationTimeoutError):
            await slow_svc.optimize_zone_payload(
                KDY, PayloadOptimizeRequest(zone_id="KDY-01", max_capacity_kg=10.0)
            )


async def test_optimization_empty_zone_and_authz(env: Env) -> None:
    service = OptimizationService(env.repo, env.policy)
    res = await service.optimize_zone_payload(
        CMB, PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=10.0)
    )
    assert res.selected_parcel_ids == []
    assert res.total_revenue == 0
    assert res.currency == "LKR"
    with pytest.raises(AuthorizationError):
        await service.optimize_zone_payload(
            KDY, PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=10.0)
        )
    driver = AuthenticatedUser("d", UserRole.DRIVER, frozenset({"CMB-01"}))
    with pytest.raises(AuthorizationError):
        await service.optimize_zone_payload(
            driver, PayloadOptimizeRequest(zone_id="CMB-01", max_capacity_kg=10.0)
        )
