"""DispatchRepository SOLID Protocol interface."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from fleetpulse.domain.models.dispatch_command import DispatchCommand
from fleetpulse.domain.models.parcel import Parcel


@runtime_checkable
class DispatchRepository(Protocol):
    """Async persistence contract for concurrency-safe parcel dispatch."""

    async def get_parcel(self, parcel_id: str) -> Parcel | None:
        """Fetch a single parcel by identifier, or `None` if not found."""
        ...

    async def claim_next_parcel_for_zone(
        self,
        zone_id: str,
        driver_id: str,
    ) -> Parcel | None:
        """Atomically lock and claim the next dispatchable parcel in `zone_id`."""
        ...

    async def record_dispatch_command(self, command: DispatchCommand) -> None:
        """Persist an auditable dispatch command."""
        ...

    async def list_pending_parcels(
        self,
        zone_id: str,
        limit: int = 100,
    ) -> Sequence[Parcel]:
        """List unassigned parcels awaiting dispatch in `zone_id`."""
        ...


__all__ = ["DispatchRepository"]
