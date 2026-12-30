"""Distributed fixed-window rate limiter backed by `AsyncCacheProvider.incr`."""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from fleetpulse.domain.interfaces import AsyncCacheProvider
from fleetpulse.exceptions import RateLimitExceededError


class FixedWindowRateLimiter:
    """Multi-worker shared counter limiter using atomic `INCR` + `EXPIRE NX`."""

    def __init__(
        self,
        cache: AsyncCacheProvider,
        limit: int,
        window_seconds: int,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if isinstance(limit, bool) or limit <= 0:
            raise ValueError("limit must be a strictly positive integer.")
        if isinstance(window_seconds, bool) or window_seconds <= 0:
            raise ValueError("window_seconds must be a strictly positive integer.")
        self._cache = cache
        self._limit = limit
        self._window_seconds = window_seconds
        self._clock = clock or time.time

    async def check(self, key: str) -> None:
        """Consume 1 unit for `key`, or raise `RateLimitExceededError` with `retry_after`."""
        now = self._clock()
        window_index = int(now) // self._window_seconds
        cache_key = f"rl:{key}:{window_index}"
        count = await self._cache.incr(cache_key, ttl_seconds=self._window_seconds)
        if count > self._limit:
            window_end = (window_index + 1) * self._window_seconds
            retry_after = float(max(1, math.ceil(window_end - now)))
            raise RateLimitExceededError(
                "Rate limit exceeded.",
                client_id=key,
                retry_after_seconds=retry_after,
            )


__all__ = ["FixedWindowRateLimiter"]

