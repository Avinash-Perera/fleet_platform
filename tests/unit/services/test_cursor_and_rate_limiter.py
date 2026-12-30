"""Offline tests for cursor codec, PostCommitActions, and FixedWindowRateLimiter."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime

import pytest

from fleetpulse.exceptions import RateLimitExceededError
from fleetpulse.repositories import InMemoryAsyncCacheAdapter
from fleetpulse.services import (
    FixedWindowRateLimiter,
    InvalidCursorError,
    PostCommitActions,
    decode_cursor,
    encode_cursor,
)

NOW = datetime(2026, 6, 1, 12, 0, 0, 123456, tzinfo=UTC)


def test_cursor_round_trip() -> None:
    encoded = encode_cursor(priority=5, sla_deadline=NOW, parcel_id="P-100", zone_id="CMB-01")
    decoded = decode_cursor(encoded, expected_zone_id="CMB-01")
    assert decoded.priority == 5
    assert decoded.sla_deadline == NOW
    assert decoded.parcel_id == "P-100"
    assert decoded.zone_id == "CMB-01"


@pytest.mark.parametrize("bad", ["", "not-base64!!!", "e30", "a" * 2048])
def test_cursor_malformed_rejected(bad: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor(bad)


def test_cursor_tampered_and_cross_zone_rejected() -> None:
    encoded = encode_cursor(priority=3, sla_deadline=NOW, parcel_id="P-1", zone_id="CMB-01")
    padded = encoded + ("=" * (-len(encoded) % 4))
    data = json.loads(base64.urlsafe_b64decode(padded))
    data["p"] = 1
    tampered = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    with pytest.raises(ValueError):
        decode_cursor(tampered)
    with pytest.raises(ValueError):
        decode_cursor(encoded, expected_zone_id="KDY-01")


def test_cursor_wrong_version_rejected() -> None:
    encoded = encode_cursor(priority=3, sla_deadline=NOW, parcel_id="P-1", zone_id="CMB-01")
    padded = encoded + ("=" * (-len(encoded) % 4))
    data = json.loads(base64.urlsafe_b64decode(padded))
    data["v"] = 99
    bad = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    with pytest.raises(InvalidCursorError):
        decode_cursor(bad)


async def test_post_commit_actions_isolate_failures(caplog: pytest.LogCaptureFixture) -> None:
    executed: list[str] = []
    actions = PostCommitActions()

    async def first() -> None:
        executed.append("first")

    async def boom() -> None:
        executed.append("boom")
        raise RuntimeError("redis blip")

    async def last() -> None:
        executed.append("last")

    actions.add(first)
    actions.add(boom)
    actions.add(last)

    with caplog.at_level(logging.ERROR):
        await actions.run(logging.getLogger("test.post_commit"))

    assert executed == ["first", "boom", "last"]
    assert "redis blip" in caplog.text
    assert len(actions) == 0


async def test_fixed_window_limiter_shared_across_instances_and_rolls_over() -> None:
    now = [1000.0]
    cache = InMemoryAsyncCacheAdapter(clock=lambda: now[0])
    worker_a = FixedWindowRateLimiter(cache, limit=3, window_seconds=60, clock=lambda: now[0])
    worker_b = FixedWindowRateLimiter(cache, limit=3, window_seconds=60, clock=lambda: now[0])

    await worker_a.check("login:1.2.3.4:ann@x.lk")
    await worker_b.check("login:1.2.3.4:ann@x.lk")
    await worker_a.check("login:1.2.3.4:ann@x.lk")

    with pytest.raises(RateLimitExceededError) as exc_info:
        await worker_b.check("login:1.2.3.4:ann@x.lk")
    assert exc_info.value.retry_after_seconds is not None
    assert exc_info.value.retry_after_seconds >= 1

    # Advance past the 60s fixed window boundary
    now[0] += 61.0
    await worker_b.check("login:1.2.3.4:ann@x.lk")

