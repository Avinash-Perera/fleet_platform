"""In-memory `DispatchRepository` for fast, offline unit tests."""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fleetpulse.domain.models import (
    DeliveryZone,
    DispatchCommand,
    Driver,
    Parcel,
    ParcelDetails,
    ParcelPage,
    ParcelRecord,
    ZonePendingSummary,
)
from fleetpulse.domain.models.parcel_record import ParcelStatus
from fleetpulse.exceptions import ConflictError, NotFoundError
from fleetpulse.services.cursor_codec import decode_cursor, encode_cursor

MAX_PAGE_LIMIT = 100


@dataclass(slots=True)
class _ParcelEntry:
    parcel: Parcel
    status: ParcelStatus = "PENDING"
    assigned_driver_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    assigned_at: datetime | None = None


def _dispatch_order(parcel: Parcel) -> tuple[int, datetime, str]:
    return (-parcel.priority, parcel.sla_deadline.astimezone(UTC), parcel.parcel_id)


class InMemoryDispatchRepository:
    """Dict-backed repository mirroring Postgres semantics (incl. tie-break and error mapping)."""

    def __init__(self) -> None:
        self._zones: dict[str, DeliveryZone] = {}
        self._drivers: dict[str, Driver] = {}
        self._parcels: dict[str, _ParcelEntry] = {}
        self._commands: list[DispatchCommand] = []
        self._lock = asyncio.Lock()

    def add_zone(self, zone: DeliveryZone) -> None:
        self._zones[zone.zone_id] = zone

    def add_driver(self, driver: Driver) -> None:
        self._drivers[driver.driver_id] = driver

    async def get_zone(self, zone_id: str) -> DeliveryZone | None:
        return self._zones.get(zone_id)

    async def create_zone(self, zone: DeliveryZone) -> DeliveryZone:
        async with self._lock:
            if zone.zone_id in self._zones:
                raise ConflictError(f"Zone already exists: {zone.zone_id}")
            if zone.parent_zone_id is not None and zone.parent_zone_id not in self._zones:
                raise NotFoundError(f"Parent zone not found: {zone.parent_zone_id}")
            self._zones[zone.zone_id] = zone
            return zone

    async def get_driver(self, driver_id: str) -> Driver | None:
        return self._drivers.get(driver_id)

    async def create_driver(self, driver: Driver) -> Driver:
        async with self._lock:
            if driver.driver_id in self._drivers:
                raise ConflictError(f"Driver already exists: {driver.driver_id}")
            if driver.zone_id not in self._zones:
                raise NotFoundError(f"Zone not found: {driver.zone_id}")
            self._drivers[driver.driver_id] = driver
            return driver

    @property
    def commands(self) -> tuple[DispatchCommand, ...]:
        return tuple(self._commands)

    async def create_parcel(self, parcel: Parcel) -> Parcel:
        async with self._lock:
            if parcel.zone_id not in self._zones:
                raise NotFoundError(f"Zone not found: {parcel.zone_id}")
            if parcel.parcel_id in self._parcels:
                raise ConflictError(f"Parcel already exists: {parcel.parcel_id}")
            self._parcels[parcel.parcel_id] = _ParcelEntry(parcel)
            return parcel

    async def get_parcel(self, parcel_id: str) -> Parcel | None:
        entry = self._parcels.get(parcel_id)
        return entry.parcel if entry else None

    async def get_parcel_record(self, parcel_id: str) -> ParcelRecord | None:
        entry = self._parcels.get(parcel_id)
        if entry is None:
            return None
        return ParcelRecord(
            parcel=entry.parcel,
            status=entry.status,
            assigned_driver_id=entry.assigned_driver_id,
        )

    async def get_parcel_with_details(self, parcel_id: str) -> ParcelDetails | None:
        entry = self._parcels.get(parcel_id)
        if entry is None:
            return None
        driver = (
            self._drivers.get(entry.assigned_driver_id)
            if entry.assigned_driver_id is not None
            else None
        )
        return ParcelDetails(
            parcel=entry.parcel,
            zone=self._zones[entry.parcel.zone_id],
            assigned_driver=driver,
            status=entry.status,
        )

    async def list_zones_with_pending_parcels(
        self,
        limit_per_zone: int = 50,
        zone_ids: Collection[str] | None = None,
    ) -> Sequence[ZonePendingSummary]:
        if limit_per_zone <= 0:
            raise ValueError("limit_per_zone must be strictly positive.")
        if zone_ids is None:
            selected_ids = sorted(self._zones)
        else:
            allowed = set(zone_ids)
            selected_ids = [zid for zid in sorted(self._zones) if zid in allowed]
        return [
            ZonePendingSummary(
                zone=self._zones[zone_id],
                pending_parcels=tuple(await self.list_pending_parcels(zone_id, limit_per_zone)),
            )
            for zone_id in selected_ids
        ]

    async def claim_next_parcel_for_zone(self, zone_id: str, driver_id: str) -> Parcel | None:
        async with self._lock:
            if zone_id not in self._zones:
                raise NotFoundError(f"Zone not found: {zone_id}")
            driver = self._drivers.get(driver_id)
            if driver is None:
                raise NotFoundError(f"Driver not found: {driver_id}")
            if not driver.active:
                raise ConflictError(f"Driver '{driver_id}' is inactive.")
            if driver.zone_id != zone_id:
                raise ConflictError(f"Driver '{driver_id}' does not belong to zone '{zone_id}'.")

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
            winner.assigned_at = datetime.now(UTC)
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

    async def list_pending_parcels_page(
        self,
        zone_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> ParcelPage:
        if limit <= 0:
            raise ValueError("limit must be strictly positive.")
        capped_limit = min(limit, MAX_PAGE_LIMIT)
        after = decode_cursor(cursor, expected_zone_id=zone_id) if cursor is not None else None
        pending = [
            r.parcel
            for r in self._parcels.values()
            if r.parcel.zone_id == zone_id and r.status == "PENDING"
        ]
        pending.sort(key=_dispatch_order)
        if after is not None:
            after_key = (-after.priority, after.sla_deadline.astimezone(UTC), after.parcel_id)
            pending = [p for p in pending if _dispatch_order(p) > after_key]

        has_more = len(pending) > capped_limit
        items = tuple(pending[:capped_limit])
        next_cursor = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_cursor(
                priority=last.priority,
                sla_deadline=last.sla_deadline,
                parcel_id=last.parcel_id,
                zone_id=zone_id,
            )
        return ParcelPage(items=items, next_cursor=next_cursor)


__all__ = ["InMemoryDispatchRepository", "MAX_PAGE_LIMIT"]
