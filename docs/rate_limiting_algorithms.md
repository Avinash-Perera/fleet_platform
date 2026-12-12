# High-Throughput Rate Limiting Algorithms (`O(1)` Memory)

This guide documents **Token Bucket** and **Sliding Window Counter** — the two `O(1)`-memory rate-limiting algorithms used by massive-throughput API gateways (Stripe, Cloudflare, AWS API Gateway) when storing thousands of individual request timestamps per client in RAM is too expensive.

Both implementations below are **100% compatible** with FleetPulse's existing [`RateLimiter`](../src/fleetpulse/domain/interfaces/rate_limiter.py) protocol and [`RateLimitExceededError`](../src/fleetpulse/exceptions.py), and pass `ruff` and `mypy --strict` on Python 3.13+.

---

## 1. Algorithm Comparison

| Algorithm | Memory per Client | Time per Request | Accuracy / Burst Behavior | Best Use Case |
|---|---|---|---|---|
| **Sliding Window Log** (`SlidingWindowRateLimiter`) | `O(max_requests)` (stores every timestamp in a `deque`) | `O(1)` amortized | **100% exact** rolling window | Moderate limits (`<= ~1,000 req/min`), strict accuracy required |
| **Token Bucket** (`TokenBucketRateLimiter`) | `O(1)` (**2 floats**: `tokens`, `last_refill`) | `O(1)` strict | **Allows controlled bursts** up to `capacity` | High-throughput APIs & gateways where short bursts are normal |
| **Sliding Window Counter** (`SlidingWindowCounterRateLimiter`) | `O(1)` (**2 ints + 1 float**: `prev_count`, `curr_count`, `window_start`) | `O(1)` strict | **Approximate** (smooths fixed-window boundary spikes via weighted overlap) | Massive-throughput APIs (`10,000+ req/sec`) needing fixed-limit semantics without storing logs |

---

## 2. Packages & File Layout

### Required Packages
- **Single-process in-memory (`dsa_core`):** **No third-party packages required.** Uses Python 3.13 standard library only (`math`, `time`, `dataclasses`, `collections.abc`) + FleetPulse's `RateLimitExceededError`.
- **Distributed multi-worker / Kubernetes (optional):** If multiple API workers must share one counter across processes/pods, install `redis` (`uv add redis`) and run the same formulas inside an atomic Redis Lua script.

### Suggested File Layout
```text
src/fleetpulse/dsa_core/
├── sliding_window_limiter.py          # Exact Sliding Window Log (already implemented)
├── token_bucket_limiter.py            # O(1) Token Bucket (drop-in code below)
└── sliding_window_counter_limiter.py  # O(1) Sliding Window Counter (drop-in code below)

tests/unit/dsa_core/
├── test_token_bucket_limiter.py
└── test_sliding_window_counter_limiter.py
```

---

## 3. Token Bucket (`TokenBucketRateLimiter`)

### How It Works
Imagine a bucket that holds at most `capacity` tokens and refills continuously at `refill_rate` tokens/second:
1. On each request at time `now`, calculate how many tokens accrued since `last_refill`:
   ```text
   tokens = min(capacity, tokens + (now - last_refill) * refill_rate)
   ```
2. If `tokens >= 1.0`, subtract `1.0` and allow the request.
3. Otherwise deny, and `retry_after_seconds = (1.0 - tokens) / refill_rate`.

### Complete Implementation (`src/fleetpulse/dsa_core/token_bucket_limiter.py`)

```python
"""Token-bucket rate limiter with O(1) memory per client."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from fleetpulse.exceptions import RateLimitExceededError


@dataclass(slots=True)
class _BucketState:
    """O(1) per-client state: exactly 2 floats."""

    tokens: float
    last_refill: float


class TokenBucketRateLimiter:
    """Per-client token-bucket rate limiter with O(1) time and O(1) space per client.

    Conforms structurally to `fleetpulse.domain.interfaces.RateLimiter`.
    """

    _capacity: float
    _refill_rate: float
    _clock: Callable[[], float]
    _buckets: dict[str, _BucketState]

    def __init__(
        self,
        capacity: float,
        refill_rate: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the token-bucket limiter.

        Args:
            capacity: Maximum burst size (bucket capacity in tokens). Must be >= 0 and finite.
            refill_rate: Tokens added per second. Must be >= 0 and finite.
            clock: Monotonic clock callable used when `timestamp` is omitted.
        """
        if not math.isfinite(capacity) or capacity < 0.0:
            raise ValueError("capacity must be a finite float >= 0.")
        if not math.isfinite(refill_rate) or refill_rate < 0.0:
            raise ValueError("refill_rate must be a finite float >= 0.")

        self._capacity = capacity
        self._refill_rate = refill_rate
        self._clock = clock
        self._buckets = {}

    @staticmethod
    def _validate_client_id(client_id: str) -> None:
        if not client_id or not client_id.strip():
            raise ValueError("client_id must be a non-empty string.")

    def _resolve_timestamp(self, timestamp: float | None) -> float:
        now = self._clock() if timestamp is None else timestamp
        if not math.isfinite(now):
            raise ValueError("timestamp must be a finite float.")
        return now

    def _refill(self, client_id: str, now: float) -> _BucketState:
        state = self._buckets.get(client_id)
        if state is None:
            state = _BucketState(tokens=self._capacity, last_refill=now)
            self._buckets[client_id] = state
            return state

        if now < state.last_refill:
            raise ValueError(
                f"Non-monotonic timestamp {now} is earlier than last refill {state.last_refill}."
            )

        elapsed = now - state.last_refill
        state.tokens = min(self._capacity, state.tokens + elapsed * self._refill_rate)
        state.last_refill = now
        return state

    def _try_acquire(self, client_id: str, timestamp: float | None) -> tuple[bool, float | None]:
        self._validate_client_id(client_id)
        now = self._resolve_timestamp(timestamp)

        if self._capacity < 1.0:
            return False, None

        state = self._refill(client_id, now)
        if state.tokens >= 1.0:
            state.tokens -= 1.0
            return True, None

        if self._refill_rate == 0.0:
            return False, None

        retry_after = max(0.0, (1.0 - state.tokens) / self._refill_rate)
        return False, retry_after

    def allow_request(self, client_id: str, timestamp: float | None = None) -> bool:
        """Consume 1 token if available, otherwise return `False` (O(1) time/space)."""
        allowed, _ = self._try_acquire(client_id, timestamp)
        return allowed

    def enforce(self, client_id: str, timestamp: float | None = None) -> None:
        """Consume 1 token or raise `RateLimitExceededError` (O(1) time/space)."""
        allowed, retry_after = self._try_acquire(client_id, timestamp)
        if allowed:
            return

        raise RateLimitExceededError(
            f"Rate limit exceeded for client '{client_id}'.",
            client_id=client_id,
            retry_after_seconds=retry_after,
        )

    def remaining_quota(self, client_id: str, timestamp: float | None = None) -> int:
        """Return whole tokens currently available for `client_id` without consuming."""
        self._validate_client_id(client_id)
        now = self._resolve_timestamp(timestamp)

        if self._capacity < 1.0:
            return 0

        state = self._refill(client_id, now)
        return int(state.tokens)

    def reset(self, client_id: str | None = None) -> None:
        """Clear token-bucket state for a single client or all clients."""
        if client_id is None:
            self._buckets.clear()
        else:
            self._buckets.pop(client_id, None)


__all__ = ["TokenBucketRateLimiter"]
```

---

## 4. Sliding Window Counter (`SlidingWindowCounterRateLimiter`)

### How It Works
Instead of storing every timestamp, it divides time into fixed windows of length `window_seconds` and keeps **only two counters** per client:
- `prev_count`: requests in the previous window
- `curr_count`: requests in the current window
- `window_start`: start timestamp of the current window

At time `now`, compute how far we are into the current window (`elapsed_ratio = (now - window_start) / window_seconds`, between `0.0` and `1.0`), then estimate the rolling count using a weighted average:
```text
estimated_count = prev_count * (1.0 - elapsed_ratio) + curr_count
```
If `estimated_count < max_requests`, increment `curr_count` and allow; otherwise deny.

### Complete Implementation (`src/fleetpulse/dsa_core/sliding_window_counter_limiter.py`)

```python
"""Sliding-window counter rate limiter with O(1) memory per client."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from fleetpulse.exceptions import RateLimitExceededError


@dataclass(slots=True)
class _CounterState:
    """O(1) per-client state: 2 ints + 1 float."""

    prev_count: int
    curr_count: int
    window_start: float


class SlidingWindowCounterRateLimiter:
    """Approximate per-client sliding-window counter with O(1) time and space.

    Conforms structurally to `fleetpulse.domain.interfaces.RateLimiter`.
    """

    _max_requests: int
    _window_seconds: float
    _clock: Callable[[], float]
    _states: dict[str, _CounterState]

    def __init__(
        self,
        max_requests: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the sliding-window counter limiter.

        Args:
            max_requests: Maximum estimated requests per rolling window. Must be >= 0.
            window_seconds: Length of each window in seconds. Must be > 0 and finite.
            clock: Monotonic clock callable used when `timestamp` is omitted.
        """
        if max_requests < 0:
            raise ValueError("max_requests must be >= 0.")
        if not math.isfinite(window_seconds) or window_seconds <= 0.0:
            raise ValueError("window_seconds must be a finite, strictly positive float.")

        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._clock = clock
        self._states = {}

    @staticmethod
    def _validate_client_id(client_id: str) -> None:
        if not client_id or not client_id.strip():
            raise ValueError("client_id must be a non-empty string.")

    def _resolve_timestamp(self, timestamp: float | None) -> float:
        now = self._clock() if timestamp is None else timestamp
        if not math.isfinite(now):
            raise ValueError("timestamp must be a finite float.")
        return now

    def _aligned_window_start(self, now: float) -> float:
        return math.floor(now / self._window_seconds) * self._window_seconds

    def _advance_and_estimate(self, client_id: str, now: float) -> tuple[_CounterState, float]:
        current_start = self._aligned_window_start(now)
        state = self._states.get(client_id)

        if state is None:
            state = _CounterState(prev_count=0, curr_count=0, window_start=current_start)
            self._states[client_id] = state
            return state, 0.0

        if current_start < state.window_start:
            raise ValueError(
                f"Non-monotonic timestamp {now} precedes current window {state.window_start}."
            )

        windows_elapsed = round((current_start - state.window_start) / self._window_seconds)
        if windows_elapsed == 1:
            state.prev_count = state.curr_count
            state.curr_count = 0
            state.window_start = current_start
        elif windows_elapsed >= 2:
            state.prev_count = 0
            state.curr_count = 0
            state.window_start = current_start

        elapsed_in_curr = max(0.0, min(self._window_seconds, now - state.window_start))
        prev_weight = 1.0 - (elapsed_in_curr / self._window_seconds)
        estimated = state.prev_count * prev_weight + state.curr_count
        return state, estimated

    def _try_acquire(self, client_id: str, timestamp: float | None) -> tuple[bool, float | None]:
        self._validate_client_id(client_id)
        now = self._resolve_timestamp(timestamp)

        if self._max_requests == 0:
            return False, None

        state, estimated = self._advance_and_estimate(client_id, now)
        if estimated + 1.0 > self._max_requests:
            # Conservative retry guidance: wait until current window rolls over or weight decays.
            window_end = state.window_start + self._window_seconds
            retry_after = max(0.0, window_end - now)
            return False, retry_after

        state.curr_count += 1
        return True, None

    def allow_request(self, client_id: str, timestamp: float | None = None) -> bool:
        """Check whether `client_id` may proceed and increment counter if allowed."""
        allowed, _ = self._try_acquire(client_id, timestamp)
        return allowed

    def enforce(self, client_id: str, timestamp: float | None = None) -> None:
        """Authorize a request or raise `RateLimitExceededError`."""
        allowed, retry_after = self._try_acquire(client_id, timestamp)
        if allowed:
            return

        raise RateLimitExceededError(
            f"Rate limit exceeded for client '{client_id}'.",
            client_id=client_id,
            retry_after_seconds=retry_after,
        )

    def remaining_quota(self, client_id: str, timestamp: float | None = None) -> int:
        """Return approximate remaining requests in the current rolling window."""
        self._validate_client_id(client_id)
        now = self._resolve_timestamp(timestamp)

        if self._max_requests == 0:
            return 0

        _, estimated = self._advance_and_estimate(client_id, now)
        return max(0, int(self._max_requests - math.ceil(estimated)))

    def reset(self, client_id: str | None = None) -> None:
        """Clear counter state for a single client or all clients."""
        if client_id is None:
            self._states.clear()
        else:
            self._states.pop(client_id, None)


__all__ = ["SlidingWindowCounterRateLimiter"]
```

---

## 5. Quick `pytest` Verification Snippets

```python
from fleetpulse.domain.interfaces import RateLimiter


def test_token_bucket_burst_and_refill() -> None:
    limiter = TokenBucketRateLimiter(capacity=3.0, refill_rate=1.0)
    assert isinstance(limiter, RateLimiter)

    # Burst of 3 allowed immediately at t=0
    assert limiter.allow_request("gw-1", timestamp=0.0) is True
    assert limiter.allow_request("gw-1", timestamp=0.0) is True
    assert limiter.allow_request("gw-1", timestamp=0.0) is True
    assert limiter.allow_request("gw-1", timestamp=0.0) is False

    # After 1.0s, 1 token refilled
    assert limiter.allow_request("gw-1", timestamp=1.0) is True


def test_sliding_window_counter_weighted_overlap() -> None:
    limiter = SlidingWindowCounterRateLimiter(max_requests=10, window_seconds=10.0)
    assert isinstance(limiter, RateLimiter)

    # 8 requests in window [0, 10)
    for i in range(8):
        assert limiter.allow_request("gw-1", timestamp=float(i)) is True

    # At t=15.0 (50% into [10, 20)), prev_count=8 contributes 8 * 0.5 = 4.0
    # So 6 more requests fit before reaching ~10.0
    assert limiter.remaining_quota("gw-1", timestamp=15.0) == 6
```

