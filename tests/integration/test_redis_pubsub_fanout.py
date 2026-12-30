"""Live Redis Pub/Sub cross-worker fan-out and atomic GETDEL ticket consumption tests."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import cast

import pytest
from redis.asyncio import Redis

from fleetpulse.repositories.redis_cache_provider import RedisCacheProvider
from fleetpulse.repositories.redis_event_broadcaster import RedisEventBroadcaster


@pytest.mark.integration
async def test_two_worker_redis_pubsub_fanout(live_redis_url: str) -> None:
    worker_a_client = Redis.from_url(live_redis_url, decode_responses=True, socket_timeout=2.0)
    worker_b_client = Redis.from_url(live_redis_url, decode_responses=True, socket_timeout=2.0)
    channel = f"zone:int-{uuid.uuid4().hex[:8]}"
    try:
        worker_a = RedisEventBroadcaster(worker_a_client)
        worker_b = RedisEventBroadcaster(worker_b_client)
        stream = cast(AsyncGenerator[str], worker_b.subscribe(channel))
        async with aclosing(stream):
            waiter = asyncio.create_task(anext(stream))
            await asyncio.sleep(0.1)
            await worker_a.publish(channel, '{"event_type":"PARCEL_ASSIGNED","zone_id":"CMB-01"}')
            received = await asyncio.wait_for(waiter, timeout=2.0)
        assert '"PARCEL_ASSIGNED"' in received
    finally:
        await worker_a_client.aclose()
        await worker_b_client.aclose()


@pytest.mark.integration
async def test_redis_getdel_single_use_ticket_under_concurrency(redis_client: Redis) -> None:
    cache = RedisCacheProvider(redis_client)
    ticket_key = f"ws_ticket:int-{uuid.uuid4().hex}"
    await cache.put(ticket_key, '{"user_id":"u-1"}', ttl_seconds=30)
    results = await asyncio.gather(*(cache.pop(ticket_key) for _ in range(25)))
    assert results.count('{"user_id":"u-1"}') == 1
    assert results.count(None) == 24
