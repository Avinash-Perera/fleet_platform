"""In-memory `DispatchRepository` for fast, offline unit tests."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from fleetpulse.domain.models import (
    DeliveryZone,
    DispatchCommand,
    Driver,
    Parcel,
    ParcelDetails,
    ZonePendingSummary,
)


@dataclass(slots=True)
class _ParcelRecord:
    parcel: Parcel
    status: str = "PENDING"
    assigned_driver_id: str | None = None


def _dispatch_order(parcel: Parcel) -> tuple[int, float]:
    return (-parcel.priority, parcel.sla_deadline.timestamp())


class InMemoryDispatchRepository:
    """Dict-backed repository mirroring the Postgres semantics (incl. claim ordering)."""

    def __init__(self) -> None:
        self._zones: dict[str, DeliveryZone] = {}
        self._drivers: dict[str, Driver] = {}
        self._parcels: dict[str, _ParcelRecord] = {}
        self._commands: list[DispatchCommand] = []
        self._lock = asyncio.Lock()

    def add_zone(self, zone: DeliveryZone) -> None:
        self._zones[zone.zone_id] = zone

    def add_driver(self, driver: Driver) -> None:
        self._drivers[driver.driver_id] = driver

    @property
    def commands(self) -> tuple[DispatchCommand, ...]:
        return tuple(self._commands)

    async def create_parcel(self, parcel: Parcel) -> Parcel:
        async with self._lock:
            if parcel.zone_id not in self._zones:
                raise ValueError(f"Unknown zone_id: {parcel.zone_id}")
            if parcel.parcel_id in self._parcels:
                raise ValueError(f"Duplicate parcel_id: {parcel.parcel_id}")
            self._parcels[parcel.parcel_id] = _ParcelRecord(parcel)
            return parcel

    async def get_parcel(self, parcel_id: str) -> Parcel | None:
        record = self._parcels.get(parcel_id)
        return record.parcel if record else None

    async def get_parcel_with_details(self, parcel_id: str) -> ParcelDetails | None:
        record = self._parcels.get(parcel_id)
        if record is None:
            return None
        driver = (
            self._drivers.get(record.assigned_driver_id)
            if record.assigned_driver_id is not None
            else None
        )
        return ParcelDetails(
            parcel=record.parcel,
            zone=self._zones[record.parcel.zone_id],
            assigned_driver=driver,
            status=record.status,
        )

    async def list_zones_with_pending_parcels(
        self,
        limit_per_zone: int = 50,
    ) -> Sequence[ZonePendingSummary]:
        if limit_per_zone <= 0:
            raise ValueError("limit_per_zone must be strictly positive.")
        return [
            ZonePendingSummary(
                zone=self._zones[zone_id],
                pending_parcels=tuple(await self.list_pending_parcels(zone_id, limit_per_zone)),
            )
            for zone_id in sorted(self._zones)
        ]

    async def claim_next_parcel_for_zone(self, zone_id: str, driver_id: str) -> Parcel | None:
        async with self._lock:
            candidates = [
                r
                for r in self._parcels.values()
                if r.parcel.zone_id == zone_id and r.status == "PENDING"
            ]
            if not candidates:
                return None
            winner = min(candidates, key=lambda r: _dispatch_order(r.parcel))
            winner.status = "ASSIGNED"
            winner.assigned_driver_id = driver_id
            return winner.parcel

    async def record_dispatch_command(self, command: DispatchCommand) -> None:
        self._commands.append(command)

    async def list_pending_parcels(self, zone_id: str, limit: int = 100) -> Sequence[Parcel]:
        if limit <= 0:
            raise ValueError("limit must be strictly positive.")
        pending = [
            r.parcel
            for r in self._parcels.values()
            if r.parcel.zone_id == zone_id and r.status == "PENDING"
        ]
        pending.sort(key=_dispatch_order)
        return pending[:limit]


__all__ = ["InMemoryDispatchRepository"]
