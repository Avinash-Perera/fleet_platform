"""RateLimiter SOLID Protocol interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class RateLimiter(Protocol):
    """Per-client request throttling contract."""

    def allow_request(self, client_id: str, timestamp: float | None = None) -> bool:
        """Return `True` if `client_id` is allowed at `timestamp`, else `False`."""
        ...

    def remaining_quota(self, client_id: str, timestamp: float | None = None) -> int:
        """Return remaining request allowance for `client_id` without consuming quota."""
        ...

    def reset(self, client_id: str | None = None) -> None:
        """Clear rate-limit state for one client, or all clients if `client_id` is `None`."""
        ...


__all__ = ["RateLimiter"]
