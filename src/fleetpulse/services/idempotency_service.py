"""Stripe-style `Idempotency-Key` state machine backed by `AsyncCacheProvider`."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from fleetpulse.domain.interfaces import AsyncCacheProvider
from fleetpulse.exceptions import ConflictError, FleetPulseError

_IDEM_KEY_RE = re.compile(r"^[\x21-\x7e]{1,128}$")
_STATE_IN_FLIGHT = "IN_FLIGHT"
_STATE_COMPLETED = "COMPLETED"
IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENT_REPLAYED_HEADER = "Idempotent-Replayed"


class InvalidIdempotencyKeyError(FleetPulseError):
    """Raised when `Idempotency-Key` is malformed (mapped to HTTP 400)."""


@dataclass(frozen=True, slots=True)
class IdempotencyDecision:
    """Result of acquiring an idempotency slot before executing a mutating handler."""

    replayed: bool
    cache_key: str
    request_sha256: str
    status_code: int | None = None
    response_body: Any = None


def validate_idempotency_key(raw_key: str) -> str:
    """Validate printable ASCII `Idempotency-Key` of length 1..128."""
    if not _IDEM_KEY_RE.fullmatch(raw_key):
        raise InvalidIdempotencyKeyError(
            "Idempotency-Key must be 1 to 128 printable ASCII characters without spaces."
        )
    return raw_key


def hash_request_payload(payload: Any) -> str:
    """Compute canonical SHA-256 hex digest of a JSON-serializable request payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(canonical).hexdigest()


class IdempotencyService:
    """Coordinates `IN_FLIGHT` locking, exact response replay, and mismatch detection."""

    def __init__(self, cache: AsyncCacheProvider, ttl_seconds: int = 86_400) -> None:
        self._cache = cache
        self._ttl = ttl_seconds

    @staticmethod
    def build_key(user_id: str, method: str, path: str, idem_key: str) -> str:
        return f"idem:{user_id}:{method.upper()}:{path}:{idem_key}"

    async def begin(
        self,
        *,
        user_id: str,
        method: str,
        path: str,
        idem_key: str,
        payload: Any,
    ) -> IdempotencyDecision:
        """Acquire an `IN_FLIGHT` slot, replay a `COMPLETED` result, or raise `ConflictError`."""
        validated = validate_idempotency_key(idem_key)
        cache_key = self.build_key(user_id, method, path, validated)
        request_sha256 = hash_request_payload(payload)
        in_flight_json = json.dumps(
            {
                "request_sha256": request_sha256,
                "state": _STATE_IN_FLIGHT,
                "status_code": None,
                "response_body": None,
            },
            separators=(",", ":"),
        )
        acquired = await self._cache.put_if_absent(cache_key, in_flight_json, ttl_seconds=self._ttl)
        if acquired:
            return IdempotencyDecision(
                replayed=False,
                cache_key=cache_key,
                request_sha256=request_sha256,
            )

        existing_raw = await self._cache.get(cache_key)
        if existing_raw is None:
            raise ConflictError("Idempotency-Key state is temporarily unavailable; retry shortly.")
        try:
            existing = json.loads(existing_raw)
        except json.JSONDecodeError as exc:
            raise ConflictError("Corrupt idempotency record for this key.") from exc

        if existing.get("request_sha256") != request_sha256:
            raise ConflictError(
                "Idempotency-Key was already used with a different request payload."
            )
        if existing.get("state") == _STATE_IN_FLIGHT:
            raise ConflictError("A request with this Idempotency-Key is already in flight.")

        return IdempotencyDecision(
            replayed=True,
            cache_key=cache_key,
            request_sha256=request_sha256,
            status_code=int(existing["status_code"]),
            response_body=existing.get("response_body"),
        )

    async def complete(
        self,
        *,
        cache_key: str,
        request_sha256: str,
        status_code: int,
        response_body: Any,
    ) -> None:
        """Persist the completed response body and status code for deterministic replay."""
        completed_json = json.dumps(
            {
                "request_sha256": request_sha256,
                "state": _STATE_COMPLETED,
                "status_code": status_code,
                "response_body": response_body,
            },
            separators=(",", ":"),
        )
        await self._cache.put(cache_key, completed_json, ttl_seconds=self._ttl)

    async def abort(self, cache_key: str) -> None:
        """Delete the `IN_FLIGHT` marker so a failed/rolled-back request can be retried."""
        await self._cache.delete(cache_key)


__all__ = [
    "IDEMPOTENCY_HEADER",
    "IDEMPOTENT_REPLAYED_HEADER",
    "IdempotencyDecision",
    "IdempotencyService",
    "InvalidIdempotencyKeyError",
    "hash_request_payload",
    "validate_idempotency_key",
]
