"""ParcelPage keyset pagination result read model."""

from __future__ import annotations

from dataclasses import dataclass

from fleetpulse.domain.models.parcel import Parcel


@dataclass(frozen=True, slots=True)
class ParcelPage:
    """Single keyset-paginated slice of pending parcels."""

    items: tuple[Parcel, ...]
    next_cursor: str | None

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None


__all__ = ["ParcelPage"]

