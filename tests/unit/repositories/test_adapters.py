"""Red-team tests for the offline in-memory adapters (no Docker, no Redis, no Postgres)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast

import pytest

from fleetpulse.domain.interfaces import (
    AsyncCacheProvider,
    DispatchRepository,
    EventBroadcaster,
    UserRepository,
)
from fleetpulse.domain.models import (
    DeliveryZone,
    DispatchCommand,
    Driver,
    Parcel,
    UserAccount,
    UserRole,
)
from fleetpulse.exceptions import ConflictError, DuplicateEmailError, NotFoundError
from fleetpulse.repositories import (
    InMemoryAsyncCacheAdapter,
    InMemoryDispatchRepository,
    InMemoryEventBroadcaster,
    InMemoryUserRepository,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _sub(bus: InMemoryEventBroadcaster, channel: str) -> AsyncGenerator[str]:
    return cast(AsyncGenerator[str], bus.subscribe(channel))


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# ---------------------------------------------------------------- cache


async def test_cache_protocol_conformance() -> None:
    assert isinstance(InMemoryAsyncCacheAdapter(), AsyncCacheProvider)


async def test_cache_get_put_delete() -> None:
    cache = InMemoryAsyncCacheAdapter()
    assert await cache.get("k") is None
    await cache.put("k", "v")
    assert await cache.get("k") == "v"
    assert await cache.delete("k") is True
    assert await cache.delete("k") is False
    assert await cache.get("k") is None


async def test_cache_ttl_expiry() -> None:
    clock = FakeClock()
    cache = InMemoryAsyncCacheAdapter(clock=clock)
    await cache.put("k", "v", ttl_seconds=10)
    clock.now += 9
    assert await cache.get("k") == "v"
    clock.now += 2
    assert await cache.get("k") is None


@pytest.mark.parametrize("ttl", [0, -1])
async def test_cache_rejects_non_positive_ttl(ttl: int) -> None:
    cache = InMemoryAsyncCacheAdapter()
    with pytest.raises(ValueError):
        await cache.put("k", "v", ttl_seconds=ttl)
    with pytest.raises(ValueError):
        await cache.incr("k", ttl_seconds=ttl)


async def test_incr_counts_and_window_is_fixed_not_sliding() -> None:
    clock = FakeClock()
    cache = InMemoryAsyncCacheAdapter(clock=clock)
    assert await cache.incr("c", ttl_seconds=10) == 1
    clock.now += 6
    assert await cache.incr("c", ttl_seconds=10) == 2  # must NOT extend the window
    clock.now += 5  # t=11 > original deadline 10
    assert await cache.incr("c", ttl_seconds=10) == 1


async def test_incr_is_atomic_under_concurrency() -> None:
    cache = InMemoryAsyncCacheAdapter()
    results = await asyncio.gather(*(cache.incr("c") for _ in range(200)))
    assert sorted(results) == list(range(1, 201))


async def test_incr_on_non_integer_raises() -> None:
    cache = InMemoryAsyncCacheAdapter()
    await cache.put("k", "abc")
    with pytest.raises(ValueError):
        await cache.incr("k")


async def test_delete_resets_counter() -> None:
    cache = InMemoryAsyncCacheAdapter()
    await cache.incr("c")
    await cache.delete("c")
    assert await cache.incr("c") == 1


# ---------------------------------------------------------------- broadcaster


async def test_broadcaster_protocol_conformance() -> None:
    assert isinstance(InMemoryEventBroadcaster(), EventBroadcaster)


async def test_broadcaster_multi_subscriber_fan_out_and_channel_isolation() -> None:
    bus = InMemoryEventBroadcaster()
    a = _sub(bus, "zone:1")
    b = _sub(bus, "zone:1")
    other = _sub(bus, "zone:2")
    async with aclosing(a), aclosing(b), aclosing(other):
        await bus.publish("zone:1", '{"n":1}')
        await bus.publish("zone:1", '{"n":2}')
        await bus.publish("zone:2", '{"n":9}')
        assert [await anext(a), await anext(a)] == ['{"n":1}', '{"n":2}']
        assert [await anext(b), await anext(b)] == ['{"n":1}', '{"n":2}']
        assert await anext(other) == '{"n":9}'
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await anext(other)  # nothing leaked from zone:1


async def test_broadcaster_unsubscribes_on_close() -> None:
    bus = InMemoryEventBroadcaster()
    stream = _sub(bus, "c")
    assert bus.subscriber_count("c") == 1
    await bus.publish("c", "x")
    assert await anext(stream) == "x"
    await stream.aclose()
    assert bus.subscriber_count("c") == 0
    await bus.publish("c", "no subscribers")  # must not raise


async def test_broadcaster_unsubscribes_on_cancellation() -> None:
    bus = InMemoryEventBroadcaster()
    stream = bus.subscribe("c")

    async def consume() -> None:
        async for _ in stream:
            pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus.subscriber_count("c") == 0


# ---------------------------------------------------------------- dispatch repo


def _repo() -> InMemoryDispatchRepository:
    repo = InMemoryDispatchRepository()
    repo.add_zone(DeliveryZone("z1", "Colombo 1", "Western"))
    repo.add_zone(DeliveryZone("z2", "Kandy", "Central"))
    repo.add_driver(Driver("d1", "Nimal", "z1", 100.0))
    return repo


def _parcel(pid: str, zone: str = "z1", priority: int = 1, hours: int = 5) -> Parcel:
    return Parcel(pid, zone, 2.0, Decimal("100.00"), NOW + timedelta(hours=hours), priority)


async def test_dispatch_repo_protocol_conformance() -> None:
    assert isinstance(InMemoryDispatchRepository(), DispatchRepository)


async def test_create_and_get_parcel() -> None:
    repo = _repo()
    p = _parcel("p1")
    assert await repo.create_parcel(p) == p
    assert await repo.get_parcel("p1") == p
    assert await repo.get_parcel("nope") is None


async def test_create_parcel_rejects_unknown_zone_and_duplicates() -> None:
    repo = _repo()
    with pytest.raises(NotFoundError):
        await repo.create_parcel(_parcel("p1", zone="ghost"))
    await repo.create_parcel(_parcel("p1"))
    with pytest.raises(ConflictError):
        await repo.create_parcel(_parcel("p1"))


async def test_get_parcel_with_details_before_and_after_claim() -> None:
    repo = _repo()
    await repo.create_parcel(_parcel("p1"))
    details = await repo.get_parcel_with_details("p1")
    assert details is not None
    assert details.status == "PENDING"
    assert details.assigned_driver is None
    assert details.zone.zone_id == "z1"
    await repo.claim_next_parcel_for_zone("z1", "d1")
    after = await repo.get_parcel_with_details("p1")
    assert after is not None
    assert after.status == "ASSIGNED"
    assert after.assigned_driver is not None
    assert after.assigned_driver.driver_id == "d1"
    assert await repo.get_parcel_with_details("nope") is None


async def test_claim_orders_by_priority_desc_then_sla_asc() -> None:
    repo = _repo()
    await repo.create_parcel(_parcel("low", priority=1, hours=1))
    await repo.create_parcel(_parcel("hi_late", priority=5, hours=9))
    await repo.create_parcel(_parcel("hi_soon", priority=5, hours=2))
    order = []
    for _ in range(3):
        claimed = await repo.claim_next_parcel_for_zone("z1", "d1")
        assert claimed is not None
        order.append(claimed.parcel_id)
    assert order == ["hi_soon", "hi_late", "low"]
    assert await repo.claim_next_parcel_for_zone("z1", "d1") is None


async def test_claim_is_zone_scoped_and_empty_safe() -> None:
    repo = _repo()
    assert await repo.claim_next_parcel_for_zone("z1", "d1") is None
    await repo.create_parcel(_parcel("p1", zone="z2"))
    assert await repo.claim_next_parcel_for_zone("z1", "d1") is None


async def test_concurrent_claims_never_double_assign() -> None:
    repo = _repo()
    for i in range(10):
        await repo.create_parcel(_parcel(f"p{i}"))
    claims = await asyncio.gather(*(repo.claim_next_parcel_for_zone("z1", "d1") for _ in range(25)))
    got = [c.parcel_id for c in claims if c is not None]
    assert len(got) == 10
    assert len(set(got)) == 10


async def test_list_pending_and_zone_summaries_exclude_assigned() -> None:
    repo = _repo()
    for i in range(3):
        await repo.create_parcel(_parcel(f"p{i}", priority=i + 1))
    await repo.claim_next_parcel_for_zone("z1", "d1")  # takes p2 (priority 3)
    pending = await repo.list_pending_parcels("z1")
    assert [p.parcel_id for p in pending] == ["p1", "p0"]
    assert len(await repo.list_pending_parcels("z1", limit=1)) == 1
    with pytest.raises(ValueError):
        await repo.list_pending_parcels("z1", limit=0)
    summaries = await repo.list_zones_with_pending_parcels(limit_per_zone=1)
    assert [s.zone.zone_id for s in summaries] == ["z1", "z2"]
    assert [p.parcel_id for p in summaries[0].pending_parcels] == ["p1"]
    assert summaries[1].pending_parcels == ()
    with pytest.raises(ValueError):
        await repo.list_zones_with_pending_parcels(limit_per_zone=0)


async def test_record_dispatch_command() -> None:
    repo = _repo()
    cmd = DispatchCommand("c1", "ASSIGN", "p1", "d1", NOW)
    await repo.record_dispatch_command(cmd)
    assert repo.commands == (cmd,)


# ---------------------------------------------------------------- user repo


def _user(uid: str = "u1", email: str = "Ann@Fleet.lk") -> UserAccount:
    return UserAccount(uid, email, "hash", UserRole.ADMIN, NOW)


async def test_user_repo_protocol_conformance() -> None:
    assert isinstance(InMemoryUserRepository(), UserRepository)


async def test_user_repo_create_and_lookup_case_insensitive() -> None:
    repo = InMemoryUserRepository()
    created = await repo.create_user(_user())
    assert created.email == "ann@fleet.lk"
    assert await repo.get_by_email("  ANN@fleet.LK ") == created
    assert await repo.get_by_id("u1") == created
    assert await repo.get_by_email("nobody@x.lk") is None
    assert await repo.get_by_id("nope") is None


async def test_user_repo_duplicate_email_rejected_and_state_unchanged() -> None:
    repo = InMemoryUserRepository()
    await repo.create_user(_user())
    with pytest.raises(DuplicateEmailError):
        await repo.create_user(_user(uid="u2", email="ann@FLEET.lk"))
    assert await repo.get_by_id("u2") is None


async def test_claim_validates_zone_and_driver() -> None:
    repo = _repo()
    repo.add_driver(Driver("inactive", "Off", "z1", 50.0, active=False))
    repo.add_driver(Driver("other_zone", "Kandy", "z2", 50.0, active=True))
    await repo.create_parcel(_parcel("p1"))
    with pytest.raises(NotFoundError):
        await repo.claim_next_parcel_for_zone("ghost", "d1")
    with pytest.raises(NotFoundError):
        await repo.claim_next_parcel_for_zone("z1", "ghost")
    with pytest.raises(ConflictError):
        await repo.claim_next_parcel_for_zone("z1", "inactive")
    with pytest.raises(ConflictError):
        await repo.claim_next_parcel_for_zone("z1", "other_zone")


async def test_cache_pop_is_atomic() -> None:
    cache = InMemoryAsyncCacheAdapter()
    await cache.put("ticket", "payload", ttl_seconds=30)
    results = await asyncio.gather(*(cache.pop("ticket") for _ in range(10)))
    assert results.count("payload") == 1
    assert results.count(None) == 9


async def test_user_repo_duplicate_id_rejected() -> None:
    repo = InMemoryUserRepository()
    await repo.create_user(_user())
    with pytest.raises(ConflictError):
        await repo.create_user(_user(email="other@x.lk"))


async def test_redis_adapters_map_errors_and_always_close_pubsub() -> None:
    from redis.exceptions import RedisError

    from fleetpulse.exceptions import RepositoryError
    from fleetpulse.repositories import RedisCacheProvider, RedisEventBroadcaster

    class BrokenPipe:
        async def __aenter__(self) -> BrokenPipe:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        def incr(self, key: str) -> None:
            return None

        def expire(self, key: str, ttl: int, nx: bool = False) -> None:
            return None

        async def execute(self) -> list[int]:
            raise RedisError("pipe down")

    closed = {"flag": False}

    class BrokenPubSub:
        async def subscribe(self, channel: str) -> None:
            return None

        async def listen(self) -> AsyncGenerator[dict[str, str]]:
            raise RedisError("stream dropped")
            yield {}  # pragma: no cover

        async def unsubscribe(self, channel: str) -> None:
            raise RedisError("unsubscribe failed")

        async def aclose(self) -> None:
            closed["flag"] = True

    class BrokenRedis:
        async def get(self, key: str) -> str | None:
            raise RedisError("boom")

        async def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool:
            raise RedisError("boom")

        async def delete(self, key: str) -> int:
            raise RedisError("boom")

        async def getdel(self, key: str) -> str | None:
            raise RedisError("boom")

        def pipeline(self, transaction: bool = True) -> BrokenPipe:
            return BrokenPipe()

        async def publish(self, channel: str, payload: str) -> int:
            raise RedisError("boom")

        def pubsub(self) -> BrokenPubSub:
            return BrokenPubSub()

    cache = RedisCacheProvider(cast(object, BrokenRedis()))  # type: ignore[arg-type]
    with pytest.raises(RepositoryError):
        await cache.get("k")
    with pytest.raises(RepositoryError):
        await cache.put("k", "v", ttl_seconds=5)
    with pytest.raises(RepositoryError):
        await cache.put_if_absent("k", "v", ttl_seconds=5)
    with pytest.raises(RepositoryError):
        await cache.delete("k")
    with pytest.raises(RepositoryError):
        await cache.pop("k")
    with pytest.raises(RepositoryError):
        await cache.incr("k", ttl_seconds=5)

    bus = RedisEventBroadcaster(cast(object, BrokenRedis()))  # type: ignore[arg-type]
    with pytest.raises(RepositoryError):
        await bus.publish("zone:CMB-01", "{}")
    with pytest.raises(RepositoryError):
        async for _ in bus.subscribe("zone:CMB-01"):
            pass
    assert closed["flag"] is True


async def test_postgres_dispatch_repo_maps_integrity_and_sqlalchemy_errors() -> None:
    from sqlalchemy.exc import IntegrityError, OperationalError

    from fleetpulse.exceptions import RepositoryError
    from fleetpulse.repositories import PostgresDispatchRepository

    class PgOrigError(Exception):
        def __init__(self, sqlstate: str, msg: str) -> None:
            super().__init__(msg)
            self.sqlstate = sqlstate

    class Savepoint:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def __aenter__(self) -> Savepoint:
            return self

        async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
            if exc is None:
                raise self._exc

    class FakeSession:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        def add(self, obj: object) -> None:
            return None

        def begin_nested(self) -> Savepoint:
            return Savepoint(self._exc)

    dup_err = IntegrityError("INSERT", {}, PgOrigError("23505", "duplicate key"))
    repo_dup = PostgresDispatchRepository(cast(object, FakeSession(dup_err)))  # type: ignore[arg-type]
    with pytest.raises(ConflictError):
        await repo_dup.create_parcel(_parcel("p1"))

    fk_err = IntegrityError("INSERT", {}, PgOrigError("23503", "foreign key violation"))
    repo_fk = PostgresDispatchRepository(cast(object, FakeSession(fk_err)))  # type: ignore[arg-type]
    with pytest.raises(NotFoundError):
        await repo_fk.create_parcel(_parcel("p1", zone="ghost"))

    op_err = OperationalError("INSERT", {}, Exception("connection reset"))
    repo_op = PostgresDispatchRepository(cast(object, FakeSession(op_err)))  # type: ignore[arg-type]
    with pytest.raises(RepositoryError):
        await repo_op.create_parcel(_parcel("p1"))
