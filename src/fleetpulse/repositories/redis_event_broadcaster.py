"""Redis Pub/Sub and in-memory implementations of `EventBroadcaster`."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from redis.asyncio import Redis
from redis.exceptions import RedisError

from fleetpulse.exceptions import RepositoryError


class RedisEventBroadcaster:
    """Cross-process fan-out via Redis Pub/Sub (client needs `decode_responses=True`)."""

    def __init__(self, client: Redis) -> None:
        self._redis = client

    async def publish(self, channel: str, payload_json: str) -> None:
        try:
            await self._redis.publish(channel, payload_json)
        except RedisError as exc:
            raise RepositoryError("Event publish failed.") from exc

    def subscribe(self, channel: str) -> AsyncIterator[str]:
        return self._listen(channel)

    async def _listen(self, channel: str) -> AsyncIterator[str]:
        pubsub = self._redis.pubsub()
        try:
            await pubsub.subscribe(channel)
            async for message in pubsub.listen():
                if message["type"] == "message":
                    yield str(message["data"])
        except RedisError as exc:
            raise RepositoryError("Event subscription failed.") from exc
        finally:
            # Always close the pubsub socket even if UNSUBSCRIBE fails on a dropped connection.
            with contextlib.suppress(RedisError):
                await pubsub.unsubscribe(channel)
            with contextlib.suppress(RedisError):
                await pubsub.aclose()


class InMemoryEventBroadcaster:
    """Per-channel `asyncio.Queue` fan-out for offline tests (single process)."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[str]]] = {}

    def subscriber_count(self, channel: str) -> int:
        return len(self._subscribers.get(channel, ()))

    async def publish(self, channel: str, payload_json: str) -> None:
        for queue in tuple(self._subscribers.get(channel, ())):
            queue.put_nowait(payload_json)

    def subscribe(self, channel: str) -> AsyncIterator[str]:
        # Register eagerly so messages published before the first `__anext__` are not lost.
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._subscribers.setdefault(channel, set()).add(queue)
        return self._listen(channel, queue)

    async def _listen(self, channel: str, queue: asyncio.Queue[str]) -> AsyncIterator[str]:
        try:
            while True:
                yield await queue.get()
        finally:
            subscribers = self._subscribers.get(channel)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    del self._subscribers[channel]


__all__ = ["InMemoryEventBroadcaster", "RedisEventBroadcaster"]
