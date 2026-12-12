"""Adversarial red-team pytest suite for `SlidingWindowRateLimiter`.

Covers normal behavior, exact boundary expiry, zero-limit and burst stress tests,
monotonic clock validation, and multi-client isolation.
"""

from __future__ import annotations

import math

import pytest

from fleetpulse.domain.interfaces.rate_limiter import RateLimiter
from fleetpulse.dsa_core.sliding_window_limiter import SlidingWindowRateLimiter
from fleetpulse.exceptions import RateLimitExceededError


class TestSlidingWindowRateLimiter:
    """Red-team tests for `SlidingWindowRateLimiter`."""

    def test_conforms_to_rate_limiter_protocol(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=10.0)
        assert isinstance(limiter, RateLimiter)

    @pytest.mark.parametrize(
        ("max_requests", "window_seconds"),
        [
            (-1, 10.0),
            (-100, 1.0),
            (5, 0.0),
            (5, -0.001),
            (5, float("inf")),
            (5, float("-inf")),
            (5, float("nan")),
        ],
    )
    def test_invalid_constructor_args_raise_value_error(
        self,
        max_requests: int,
        window_seconds: float,
    ) -> None:
        with pytest.raises(ValueError):
            SlidingWindowRateLimiter(max_requests=max_requests, window_seconds=window_seconds)

    @pytest.mark.parametrize("bad_client", ["", " ", "   \t\n"])
    def test_blank_client_id_rejected(self, bad_client: str) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=10.0)
        with pytest.raises(ValueError):
            limiter.allow_request(bad_client, timestamp=1.0)
        with pytest.raises(ValueError):
            limiter.remaining_quota(bad_client, timestamp=1.0)

    @pytest.mark.parametrize("bad_ts", [float("nan"), float("inf"), float("-inf")])
    def test_non_finite_timestamp_rejected(self, bad_ts: float) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=10.0)
        with pytest.raises(ValueError):
            limiter.allow_request("dispatcher-cmb", timestamp=bad_ts)

    def test_allows_up_to_limit_and_rejects_excess(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=10.0)

        assert limiter.remaining_quota("client-a", timestamp=100.0) == 3
        assert limiter.allow_request("client-a", timestamp=100.0) is True
        assert limiter.allow_request("client-a", timestamp=101.0) is True
        assert limiter.allow_request("client-a", timestamp=102.0) is True
        assert limiter.remaining_quota("client-a", timestamp=102.0) == 0

        # 4th and 5th requests inside the window must be denied
        assert limiter.allow_request("client-a", timestamp=102.5) is False
        assert limiter.allow_request("client-a", timestamp=109.999) is False

    def test_exact_window_boundary_expiry(self) -> None:
        """Timestamp at t=0.0 with window=10.0 is active at 9.999999 and expired at 10.0."""
        limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=10.0)

        assert limiter.allow_request("edge-client", timestamp=0.0) is True
        assert limiter.allow_request("edge-client", timestamp=9.999999) is False
        assert limiter.remaining_quota("edge-client", timestamp=9.999999) == 0

        # Exact boundary: now - ts == window_seconds -> expired
        assert limiter.remaining_quota("edge-client", timestamp=10.0) == 1
        assert limiter.allow_request("edge-client", timestamp=10.0) is True

    def test_rejected_requests_do_not_consume_or_extend_window(self) -> None:
        """Spamming denied requests must never poison future quota recovery."""
        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=5.0)

        assert limiter.allow_request("spammer", timestamp=0.0) is True
        assert limiter.allow_request("spammer", timestamp=0.1) is True

        # Hammer with 50 denied requests right before expiry
        for i in range(50):
            assert limiter.allow_request("spammer", timestamp=4.0 + i * 0.01) is False

        # Once t=0.0 and t=0.1 expire at t=5.1, full quota (2) must be restored
        assert limiter.remaining_quota("spammer", timestamp=5.1) == 2
        assert limiter.allow_request("spammer", timestamp=5.1) is True
        assert limiter.allow_request("spammer", timestamp=5.2) is True
        assert limiter.allow_request("spammer", timestamp=5.3) is False

    def test_true_sliding_window_not_fixed_buckets(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=10.0)

        assert limiter.allow_request("rider-api", timestamp=0.0) is True
        assert limiter.allow_request("rider-api", timestamp=4.0) is True
        assert limiter.allow_request("rider-api", timestamp=8.0) is True
        assert limiter.allow_request("rider-api", timestamp=9.0) is False

        # At t=10.0 only the t=0.0 slot expires -> exactly 1 slot opens
        assert limiter.allow_request("rider-api", timestamp=10.0) is True
        assert limiter.allow_request("rider-api", timestamp=10.5) is False

        # At t=14.0 the t=4.0 slot expires -> 1 more slot opens
        assert limiter.allow_request("rider-api", timestamp=14.0) is True
        assert limiter.allow_request("rider-api", timestamp=14.1) is False

    def test_zero_limit_always_denies_and_never_records(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=0, window_seconds=10.0)

        assert limiter.remaining_quota("locked-client", timestamp=1.0) == 0
        assert limiter.allow_request("locked-client", timestamp=1.0) is False
        assert limiter.allow_request("locked-client", timestamp=100.0) is False

        with pytest.raises(RateLimitExceededError) as exc_info:
            limiter.enforce("locked-client", timestamp=101.0)
        assert exc_info.value.client_id == "locked-client"
        assert exc_info.value.retry_after_seconds is None

    def test_backwards_timestamp_raises_value_error(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=10.0)
        assert limiter.allow_request("mono-client", timestamp=50.0) is True

        with pytest.raises(ValueError):
            limiter.allow_request("mono-client", timestamp=49.999)

    def test_enforce_raises_with_accurate_retry_after(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=10.0)
        limiter.enforce("api-key-1", timestamp=20.0)
        limiter.enforce("api-key-1", timestamp=24.0)

        with pytest.raises(RateLimitExceededError) as exc_info:
            limiter.enforce("api-key-1", timestamp=26.5)

        assert exc_info.value.client_id == "api-key-1"
        assert exc_info.value.retry_after_seconds is not None
        # Oldest active request was at 20.0; it expires at 30.0 -> 3.5s remaining
        assert math.isclose(exc_info.value.retry_after_seconds, 3.5, rel_tol=1e-6)

    def test_multi_client_isolation_and_reset(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=60.0)

        assert limiter.allow_request("colombo-hub", timestamp=1.0) is True
        assert limiter.allow_request("colombo-hub", timestamp=2.0) is False
        assert limiter.allow_request("kandy-hub", timestamp=2.0) is True

        # Reset single client leaves other client untouched
        limiter.reset("colombo-hub")
        assert limiter.remaining_quota("colombo-hub", timestamp=3.0) == 1
        assert limiter.remaining_quota("kandy-hub", timestamp=3.0) == 0

        # Global reset clears everyone
        limiter.reset()
        assert limiter.remaining_quota("kandy-hub", timestamp=3.0) == 1

    def test_custom_clock_used_when_timestamp_omitted(self) -> None:
        ticks = iter([10.0, 10.5, 11.0, 20.0])
        limiter = SlidingWindowRateLimiter(
            max_requests=2,
            window_seconds=10.0,
            clock=lambda: next(ticks),
        )

        assert limiter.allow_request("clock-client") is True  # t=10.0
        assert limiter.allow_request("clock-client") is True  # t=10.5
        assert limiter.allow_request("clock-client") is False  # t=11.0
        assert limiter.allow_request("clock-client") is True  # t=20.0 (t=10.0 expired)

    def test_high_volume_burst_stress(self) -> None:
        """5,000 requests spaced 0.01s apart over 50s with limit=10 per 1.0s window."""
        limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=1.0)
        allowed = 0
        for i in range(5_000):
            ts = round(i * 0.01, 6)
            if limiter.allow_request("burst-client", timestamp=ts):
                allowed += 1

        # 50 seconds * 10 req/sec = exactly 500 allowed requests
        assert allowed == 500
