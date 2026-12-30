"""Shared strict Pydantic v2 configuration and constrained types for DTOs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field

REQUEST_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)
RESPONSE_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)


def _require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware.")
    return value


def _reject_nul_byte(value: str) -> str:
    if "\x00" in value:
        raise ValueError("String must not contain NUL bytes.")
    return value


NonBlankStr = Annotated[str, Field(min_length=1, max_length=256), AfterValidator(_reject_nul_byte)]
AwareDatetime = Annotated[datetime, AfterValidator(_require_aware)]
PositiveWeightKg = Annotated[float, Field(gt=0, allow_inf_nan=False)]
FeeDecimal = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
Priority = Annotated[int, Field(ge=1, le=5)]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
