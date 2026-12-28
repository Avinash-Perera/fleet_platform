"""EventBroadcaster SOLID Protocol interface."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable


@runtime_checkable
class EventBroadcaster(Protocol):
    """Publish/subscribe fan-out so every worker process can reach every WebSocket."""

    async def publish(self, channel: str, payload_json: str) -> None:
        """Broadcast `payload_json` to all subscribers of `channel`."""
        ...

    def subscribe(self, channel: str) -> AsyncIterator[str]:
        """Return an async iterator of messages; closing it unsubscribes."""
        ...


__all__ = ["EventBroadcaster"]
