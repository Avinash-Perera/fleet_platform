"""Shared pure-Python validation helpers for domain entities."""

from __future__ import annotations

import math
from datetime import datetime


def require_non_empty(value: str, field_name: str) -> None:
    """Raise `ValueError` if `value` is empty or whitespace-only."""
    if not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def require_finite(value: float, field_name: str) -> None:
    """Raise `ValueError` if `value` is NaN or infinite."""
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be a finite number.")


def require_tz_aware(value: datetime, field_name: str) -> None:
    """Raise `ValueError` if `value` lacks timezone offset information."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware.")
