"""Versioned, integrity-checked base64url JSON codec for keyset pagination cursors."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime

CURSOR_VERSION = 1
_EXPECTED_KEYS = frozenset({"v", "p", "d", "id", "z", "sig"})
_INTEGRITY_KEY = b"fleetpulse-keyset-cursor-v1"
_MAX_CURSOR_LENGTH = 1024


class InvalidCursorError(ValueError):
    """Raised when a pagination cursor is malformed, unsupported, or tampered."""


@dataclass(frozen=True, slots=True)
class ParcelCursor:
    """Decoded cursor position matching `(priority DESC, sla_deadline ASC, parcel_id ASC)`."""

    priority: int
    sla_deadline: datetime
    parcel_id: str
    zone_id: str | None = None


def _compute_signature(
    *,
    version: int,
    priority: int,
    sla_deadline_iso: str,
    parcel_id: str,
    zone_id: str | None,
) -> str:
    payload = json.dumps(
        [version, zone_id, priority, sla_deadline_iso, parcel_id],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    return hashlib.blake2s(payload, digest_size=12, key=_INTEGRITY_KEY).hexdigest()


def encode_cursor(
    *,
    priority: int,
    sla_deadline: datetime,
    parcel_id: str,
    zone_id: str | None = None,
) -> str:
    """Encode a keyset cursor as unpadded base64url JSON with version and integrity tag."""
    if isinstance(priority, bool) or not 1 <= priority <= 5:
        raise ValueError("priority must be an integer between 1 and 5 inclusive.")
    if sla_deadline.tzinfo is None or sla_deadline.utcoffset() is None:
        raise ValueError("sla_deadline must be timezone-aware.")
    if not parcel_id or not parcel_id.strip() or "\x00" in parcel_id:
        raise ValueError("parcel_id must be a non-empty string without NUL bytes.")
    if zone_id is not None and (not zone_id.strip() or "\x00" in zone_id):
        raise ValueError("zone_id must be non-empty without NUL bytes when provided.")

    deadline_iso = sla_deadline.astimezone(UTC).isoformat()
    sig = _compute_signature(
        version=CURSOR_VERSION,
        priority=priority,
        sla_deadline_iso=deadline_iso,
        parcel_id=parcel_id,
        zone_id=zone_id,
    )
    body = {
        "v": CURSOR_VERSION,
        "p": priority,
        "d": deadline_iso,
        "id": parcel_id,
        "z": zone_id,
        "sig": sig,
    }
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_cursor(cursor: str, *, expected_zone_id: str | None = None) -> ParcelCursor:
    """Decode and validate a keyset cursor; raises `InvalidCursorError` (`ValueError`)."""
    if not cursor or len(cursor) > _MAX_CURSOR_LENGTH:
        raise InvalidCursorError("Invalid pagination cursor.")
    try:
        cursor.encode("ascii")
        padded = cursor + ("=" * (-len(cursor) % 4))
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        # Reject non-canonical trailing padding bits or whitespace mutations.
        if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != cursor:
            raise InvalidCursorError("Invalid pagination cursor.")
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, binascii.Error, json.JSONDecodeError, ValueError) as exc:
        if isinstance(exc, InvalidCursorError):
            raise
        raise InvalidCursorError("Invalid pagination cursor.") from exc

    if not isinstance(data, dict) or set(data.keys()) != _EXPECTED_KEYS:
        raise InvalidCursorError("Invalid pagination cursor.")

    version = data["v"]
    priority = data["p"]
    deadline_iso = data["d"]
    parcel_id = data["id"]
    zone_id = data["z"]
    sig = data["sig"]

    if isinstance(version, bool) or version != CURSOR_VERSION:
        raise InvalidCursorError("Unsupported pagination cursor version.")
    if isinstance(priority, bool) or not isinstance(priority, int) or not 1 <= priority <= 5:
        raise InvalidCursorError("Invalid pagination cursor.")
    if not isinstance(deadline_iso, str) or not deadline_iso:
        raise InvalidCursorError("Invalid pagination cursor.")
    if not isinstance(parcel_id, str) or not parcel_id.strip() or "\x00" in parcel_id:
        raise InvalidCursorError("Invalid pagination cursor.")
    if zone_id is not None and (
        not isinstance(zone_id, str) or not zone_id.strip() or "\x00" in zone_id
    ):
        raise InvalidCursorError("Invalid pagination cursor.")
    if not isinstance(sig, str) or not sig:
        raise InvalidCursorError("Invalid pagination cursor.")

    expected_sig = _compute_signature(
        version=version,
        priority=priority,
        sla_deadline_iso=deadline_iso,
        parcel_id=parcel_id,
        zone_id=zone_id,
    )
    if not hmac.compare_digest(sig, expected_sig):
        raise InvalidCursorError("Invalid pagination cursor.")

    try:
        sla_deadline = datetime.fromisoformat(deadline_iso)
    except ValueError as exc:
        raise InvalidCursorError("Invalid pagination cursor.") from exc
    if sla_deadline.tzinfo is None or sla_deadline.utcoffset() is None:
        raise InvalidCursorError("Invalid pagination cursor.")

    if expected_zone_id is not None and zone_id is not None and zone_id != expected_zone_id:
        raise InvalidCursorError("Pagination cursor does not belong to this zone.")

    return ParcelCursor(
        priority=priority,
        sla_deadline=sla_deadline.astimezone(UTC),
        parcel_id=parcel_id,
        zone_id=zone_id,
    )


__all__ = ["CURSOR_VERSION", "InvalidCursorError", "ParcelCursor", "decode_cursor", "encode_cursor"]
