"""Sliding-window rate limiter backed by `collections.deque`.

Milestone 1A — Day 1 (Udemy Section 10: Queues & Deques).
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable

from fleetpulse.exceptions import RateLimitExceededError


class SlidingWindowRateLimiter:
    """Per-client sliding-window log rate limiter backed by `collections.deque`.

    Conforms structurally to `fleetpulse.domain.interfaces.RateLimiter`.

    Data Structure & Complexity Contract:
        - Store accepted request timestamps per `client_id` in a `deque[float]`
          in non-decreasing (monotonic) order.
        - Active window at time `now` is `(now - window_seconds, now]`.
          Any recorded timestamp `ts <= now - window_seconds` is expired and
          evicted from the left of the deque.
        - `allow_request`: O(1) amortized time per call (each timestamp is
          appended once and popped from the left at most once).
        - Space: O(min(total_requests, max_requests)) per active client.
    """

    _max_requests: int
    _window_seconds: float
    _clock: Callable[[], float]
    _windows: dict[str, deque[float]]

    def __init__(
        self,
        max_requests: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the sliding-window rate limiter.

        Args:
            max_requests: Maximum allowed requests per client within any
                rolling `window_seconds` interval. Must be `>= 0`.
            window_seconds: Length of the rolling window in seconds. Must be
                strictly positive and finite.
            clock: Monotonic clock callable used when `timestamp` is omitted.

        Raises:
            ValueError: If `max_requests < 0` or `window_seconds <= 0` or non-finite.
        """
        if max_requests < 0:
            raise ValueError("max_requests must be >= 0.")
        if not math.isfinite(window_seconds) or window_seconds <= 0.0:
            raise ValueError("window_seconds must be a finite, strictly positive float.")

        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._clock = clock
        self._windows = {}

    @staticmethod
    def _validate_client_id(client_id: str) -> None:
        if not client_id or not client_id.strip():
            raise ValueError("client_id must be a non-empty string.")

    def _resolve_timestamp(self, timestamp: float | None) -> float:
        now = self._clock() if timestamp is None else timestamp
        if not math.isfinite(now):
            raise ValueError("timestamp must be a finite float.")
        return now

    def _evict_expired(self, client_id: str, now: float) -> deque[float] | None:
        """Enforce monotonic timestamps and evict expired entries from the left.

        Removes empty client deques from `self._windows` to prevent unbounded
        dictionary growth from idle clients.
        """
        window = self._windows.get(client_id)
        if window is None:
            return None

        if window and now < window[-1]:
            raise ValueError(
                f"Non-monotonic timestamp {now} is earlier than newest event {window[-1]}."
            )

        while window and window[0] + self._window_seconds <= now:
            window.popleft()

        if not window:
            del self._windows[client_id]
            return None

        return window

    def _try_acquire(self, client_id: str, timestamp: float | None) -> tuple[bool, float | None]:
        """Validate inputs, evict expired entries, and attempt to record a request."""
        self._validate_client_id(client_id)
        now = self._resolve_timestamp(timestamp)

        if self._max_requests == 0:
            return False, None

        window = self._evict_expired(client_id, now)
        if window is not None and len(window) >= self._max_requests:
            retry_after = max(0.0, (window[0] + self._window_seconds) - now)
            return False, retry_after

        if window is None:
            window = deque[float]()
            self._windows[client_id] = window

        window.append(now)
        return True, None

    def allow_request(self, client_id: str, timestamp: float | None = None) -> bool:
        """Check whether `client_id` may proceed and record the request if allowed.

        Time Complexity: O(1) amortized.
        Space Complexity: O(1) amortized (bounded by `max_requests` per client).
        """
        allowed, _ = self._try_acquire(client_id, timestamp)
        return allowed

    def enforce(self, client_id: str, timestamp: float | None = None) -> None:
        """Authorize a request or raise `RateLimitExceededError` with retry guidance.

        Time Complexity: O(1) amortized.
        """
        allowed, retry_after = self._try_acquire(client_id, timestamp)
        if allowed:
            return

        if self._max_requests == 0:
            raise RateLimitExceededError(
                f"Rate limit is 0; all requests denied for client '{client_id}'.",
                client_id=client_id,
                retry_after_seconds=None,
            )

        raise RateLimitExceededError(
            f"Rate limit exceeded for client '{client_id}'.",
            client_id=client_id,
            retry_after_seconds=retry_after,
        )

    def remaining_quota(self, client_id: str, timestamp: float | None = None) -> int:
        """Return remaining request allowance for `client_id` without consuming quota.

        Time Complexity: O(1) amortized.
        """
        self._validate_client_id(client_id)
        now = self._resolve_timestamp(timestamp)

        if self._max_requests == 0:
            return 0

        window = self._evict_expired(client_id, now)
        used = len(window) if window is not None else 0
        return max(0, self._max_requests - used)

    def reset(self, client_id: str | None = None) -> None:
        """Clear sliding-window state for a single client or all clients.

        Time Complexity: O(1) for a single client; O(C) when `client_id is None`.
        """
        if client_id is None:
            self._windows.clear()
        else:
            self._windows.pop(client_id, None)


__all__ = ["SlidingWindowRateLimiter"]
