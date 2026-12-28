"""PostgreSQL implementation of `DispatchRepository` (SQLAlchemy 2.0 async)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from fleetpulse.domain.models import (
    DispatchCommand,
    Parcel,
    ParcelDetails,
    ZonePendingSummary,
)
from fleetpulse.repositories._mappers import (
    parcel_details_to_domain,
    parcel_to_domain,
    zone_to_domain,
)
from fleetpulse.repositories.orm_models import (
    DeliveryZoneModel,
    DispatchCommandModel,
    ParcelModel,
)

PENDING = "PENDING"
ASSIGNED = "ASSIGNED"


def build_claim_statement(zone_id: str) -> Select[ParcelModel]:
    """Highest priority, earliest SLA pending parcel; row-locked, skipping locked rows."""
    return (
        select(ParcelModel)
        .where(ParcelModel.zone_id == zone_id, ParcelModel.status == PENDING)
        .order_by(ParcelModel.priority.desc(), ParcelModel.sla_deadline.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def build_parcel_details_statement(parcel_id: str) -> Select[ParcelModel]:
    """Single-statement LEFT OUTER JOINs to zone and driver (zero N+1)."""
    return (
        select(ParcelModel)
        .where(ParcelModel.parcel_id == parcel_id)
        .options(joinedload(ParcelModel.zone), joinedload(ParcelModel.assigned_driver))
    )


class PostgresDispatchRepository:
    """Session-scoped repository; the caller owns the transaction (commit/rollback)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_parcel(self, parcel: Parcel) -> Parcel:
        row = ParcelModel(
            parcel_id=parcel.parcel_id,
            zone_id=parcel.zone_id,
            weight_kg=parcel.weight_kg,
            delivery_fee=parcel.delivery_fee,
            currency=parcel.currency,
            priority=parcel.priority,
            sla_deadline=parcel.sla_deadline,
            status=PENDING,
        )
        self._session.add(row)
        await self._session.flush()
        return parcel_to_domain(row)

    async def get_parcel(self, parcel_id: str) -> Parcel | None:
        row = await self._session.get(ParcelModel, parcel_id)
        return parcel_to_domain(row) if row is not None else None

    async def get_parcel_with_details(self, parcel_id: str) -> ParcelDetails | None:
        result = await self._session.execute(build_parcel_details_statement(parcel_id))
        row = result.unique().scalar_one_or_none()
        return parcel_details_to_domain(row) if row is not None else None

    async def list_zones_with_pending_parcels(
        self,
        limit_per_zone: int = 50,
    ) -> Sequence[ZonePendingSummary]:
        if limit_per_zone <= 0:
            raise ValueError("limit_per_zone must be strictly positive.")
        stmt = (
            select(DeliveryZoneModel)
            .options(
                selectinload(DeliveryZoneModel.parcels.and_(ParcelModel.status == PENDING)),
            )
            .order_by(DeliveryZoneModel.zone_id)
        )
        zones = (await self._session.execute(stmt)).scalars().all()
        return [
            ZonePendingSummary(
                zone=zone_to_domain(z),
                pending_parcels=tuple(parcel_to_domain(p) for p in z.parcels[:limit_per_zone]),
            )
            for z in zones
        ]

    async def claim_next_parcel_for_zone(self, zone_id: str, driver_id: str) -> Parcel | None:
        row = (await self._session.execute(build_claim_statement(zone_id))).scalar_one_or_none()
        if row is None:
            return None
        row.status = ASSIGNED
        row.assigned_driver_id = driver_id
        await self._session.flush()
        return parcel_to_domain(row)

    async def record_dispatch_command(self, command: DispatchCommand) -> None:
        self._session.add(
            DispatchCommandModel(
                command_id=command.command_id,
                action=command.action,
                parcel_id=command.parcel_id,
                driver_id=command.driver_id,
                issued_at=command.issued_at,
                reason=command.reason,
            )
        )
        await self._session.flush()

    async def list_pending_parcels(self, zone_id: str, limit: int = 100) -> Sequence[Parcel]:
        if limit <= 0:
            raise ValueError("limit must be strictly positive.")
        stmt = (
            select(ParcelModel)
            .where(ParcelModel.zone_id == zone_id, ParcelModel.status == PENDING)
            .order_by(ParcelModel.priority.desc(), ParcelModel.sla_deadline.asc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [parcel_to_domain(r) for r in rows]


__all__ = [
    "PostgresDispatchRepository",
    "build_claim_statement",
    "build_parcel_details_statement",
]
