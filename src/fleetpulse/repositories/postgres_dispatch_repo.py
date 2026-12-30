"""PostgreSQL implementation of `DispatchRepository` (SQLAlchemy 2.0 async)."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import UTC, datetime

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload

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
from fleetpulse.exceptions import ConflictError, NotFoundError, RepositoryError
from fleetpulse.repositories._mappers import (
    driver_to_domain,
    parcel_details_to_domain,
    parcel_record_to_domain,
    parcel_to_domain,
    zone_to_domain,
)
from fleetpulse.repositories.orm_models import (
    DeliveryZoneModel,
    DispatchCommandModel,
    DriverModel,
    ParcelModel,
)
from fleetpulse.services.cursor_codec import ParcelCursor, decode_cursor, encode_cursor

PENDING = "PENDING"
ASSIGNED = "ASSIGNED"
MAX_PAGE_LIMIT = 100


def _sqlstate(exc: IntegrityError) -> str | None:
    orig = getattr(exc, "orig", None)
    for attr in ("sqlstate", "pgcode"):
        code = getattr(orig, attr, None)
        if isinstance(code, str):
            return code
    return None


def _map_integrity_error(exc: IntegrityError, *, entity: str) -> ConflictError | NotFoundError:
    sqlstate = _sqlstate(exc)
    text = str(exc.orig).lower() if exc.orig is not None else str(exc).lower()
    if sqlstate == "23505" or "unique" in text or "duplicate key" in text:
        return ConflictError(f"{entity} already exists.")
    if sqlstate == "23503" or "foreign key" in text:
        return NotFoundError(f"Referenced record for {entity} was not found.")
    return ConflictError(f"Integrity constraint violated for {entity}.")


def build_claim_statement(zone_id: str) -> Select[ParcelModel]:
    """Highest priority, earliest SLA, lowest parcel_id pending parcel; SKIP LOCKED."""
    return (
        select(ParcelModel)
        .where(ParcelModel.zone_id == zone_id, ParcelModel.status == PENDING)
        .order_by(
            ParcelModel.priority.desc(),
            ParcelModel.sla_deadline.asc(),
            ParcelModel.parcel_id.asc(),
        )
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


def build_pending_parcels_page_statement(
    zone_id: str,
    limit: int,
    after: ParcelCursor | None = None,
) -> Select[ParcelModel]:
    """Keyset pagination query aligned to `ix_parcels_pending_queue` (`limit + 1` fetch)."""
    capped_limit = min(limit, MAX_PAGE_LIMIT)
    stmt = select(ParcelModel).where(ParcelModel.zone_id == zone_id, ParcelModel.status == PENDING)
    if after is not None:
        # Expanded predicate for mixed sort directions: (priority DESC, sla ASC, parcel_id ASC).
        stmt = stmt.where(
            or_(
                ParcelModel.priority < after.priority,
                and_(
                    ParcelModel.priority == after.priority,
                    or_(
                        ParcelModel.sla_deadline > after.sla_deadline,
                        and_(
                            ParcelModel.sla_deadline == after.sla_deadline,
                            ParcelModel.parcel_id > after.parcel_id,
                        ),
                    ),
                ),
            )
        )
    return stmt.order_by(
        ParcelModel.priority.desc(),
        ParcelModel.sla_deadline.asc(),
        ParcelModel.parcel_id.asc(),
    ).limit(capped_limit + 1)


def build_zones_with_pending_statement(
    limit_per_zone: int,
    zone_ids: Collection[str] | None = None,
) -> Select[DeliveryZoneModel, ParcelModel]:
    """Push both zone filtering and per-zone top-N limiting into SQL via ROW_NUMBER()."""
    rn = (
        func.row_number()
        .over(
            partition_by=ParcelModel.zone_id,
            order_by=(
                ParcelModel.priority.desc(),
                ParcelModel.sla_deadline.asc(),
                ParcelModel.parcel_id.asc(),
            ),
        )
        .label("rn")
    )
    ranked_stmt = select(ParcelModel, rn).where(ParcelModel.status == PENDING)
    if zone_ids is not None:
        ranked_stmt = ranked_stmt.where(ParcelModel.zone_id.in_(tuple(sorted(zone_ids))))
    ranked = ranked_stmt.subquery("ranked_pending")
    top_subq = select(ranked).where(ranked.c.rn <= limit_per_zone).subquery("top_pending")
    top_parcel = aliased(ParcelModel, top_subq)

    stmt = (
        select(DeliveryZoneModel, top_parcel)
        .outerjoin(top_parcel, DeliveryZoneModel.zone_id == top_subq.c.zone_id)
        .order_by(DeliveryZoneModel.zone_id.asc(), top_subq.c.rn.asc())
    )
    if zone_ids is not None:
        stmt = stmt.where(DeliveryZoneModel.zone_id.in_(tuple(sorted(zone_ids))))
    return stmt


class PostgresDispatchRepository:
    """Session-scoped repository; the caller owns the transaction (commit/rollback)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_zone(self, zone_id: str) -> DeliveryZone | None:
        try:
            row = await self._session.get(DeliveryZoneModel, zone_id)
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch delivery zone.") from exc
        return zone_to_domain(row) if row is not None else None

    async def create_zone(self, zone: DeliveryZone) -> DeliveryZone:
        row = DeliveryZoneModel(
            zone_id=zone.zone_id,
            name=zone.name,
            region=zone.region,
            parent_zone_id=zone.parent_zone_id,
            sla_target_minutes=zone.sla_target_minutes,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
        except IntegrityError as exc:
            raise _map_integrity_error(exc, entity=f"zone '{zone.zone_id}'") from exc
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to create delivery zone.") from exc
        return zone_to_domain(row)

    async def get_driver(self, driver_id: str) -> Driver | None:
        try:
            row = await self._session.get(DriverModel, driver_id)
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch driver.") from exc
        return driver_to_domain(row) if row is not None else None

    async def create_driver(self, driver: Driver) -> Driver:
        row = DriverModel(
            driver_id=driver.driver_id,
            name=driver.name,
            zone_id=driver.zone_id,
            max_capacity_kg=driver.max_capacity_kg,
            active=driver.active,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
        except IntegrityError as exc:
            raise _map_integrity_error(exc, entity=f"driver '{driver.driver_id}'") from exc
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to create driver.") from exc
        return driver_to_domain(row)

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
        try:
            # SAVEPOINT keeps the outer session usable if a unique or FK error occurs.
            async with self._session.begin_nested():
                self._session.add(row)
        except IntegrityError as exc:
            raise _map_integrity_error(exc, entity=f"parcel '{parcel.parcel_id}'") from exc
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to create parcel.") from exc
        return parcel_to_domain(row)

    async def get_parcel(self, parcel_id: str) -> Parcel | None:
        try:
            row = await self._session.get(ParcelModel, parcel_id)
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch parcel.") from exc
        return parcel_to_domain(row) if row is not None else None

    async def get_parcel_record(self, parcel_id: str) -> ParcelRecord | None:
        try:
            row = await self._session.get(ParcelModel, parcel_id)
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch parcel record.") from exc
        return parcel_record_to_domain(row) if row is not None else None

    async def get_parcel_with_details(self, parcel_id: str) -> ParcelDetails | None:
        try:
            result = await self._session.execute(build_parcel_details_statement(parcel_id))
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch parcel details.") from exc
        row = result.unique().scalar_one_or_none()
        return parcel_details_to_domain(row) if row is not None else None

    async def list_zones_with_pending_parcels(
        self,
        limit_per_zone: int = 50,
        zone_ids: Collection[str] | None = None,
    ) -> Sequence[ZonePendingSummary]:
        if limit_per_zone <= 0:
            raise ValueError("limit_per_zone must be strictly positive.")
        if zone_ids is not None and len(zone_ids) == 0:
            return []
        stmt = build_zones_with_pending_statement(limit_per_zone, zone_ids=zone_ids)
        try:
            rows = (await self._session.execute(stmt)).all()
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to list pending parcels by zone.") from exc

        grouped: dict[str, tuple[DeliveryZone, list[Parcel]]] = {}
        for zone_row, parcel_row in rows:
            entry = grouped.get(zone_row.zone_id)
            if entry is None:
                entry = (zone_to_domain(zone_row), [])
                grouped[zone_row.zone_id] = entry
            if parcel_row is not None:
                entry[1].append(parcel_to_domain(parcel_row))
        return [
            ZonePendingSummary(zone=zone, pending_parcels=tuple(parcels))
            for zone, parcels in grouped.values()
        ]

    async def claim_next_parcel_for_zone(self, zone_id: str, driver_id: str) -> Parcel | None:
        try:
            zone = await self._session.get(DeliveryZoneModel, zone_id)
            if zone is None:
                raise NotFoundError(f"Zone not found: {zone_id}")
            driver = await self._session.get(DriverModel, driver_id)
            if driver is None:
                raise NotFoundError(f"Driver not found: {driver_id}")
            if not driver.active:
                raise ConflictError(f"Driver '{driver_id}' is inactive.")
            if driver.zone_id != zone_id:
                raise ConflictError(f"Driver '{driver_id}' does not belong to zone '{zone_id}'.")

            row = (await self._session.execute(build_claim_statement(zone_id))).scalar_one_or_none()
            if row is None:
                return None
            async with self._session.begin_nested():
                row.status = ASSIGNED
                row.assigned_driver_id = driver_id
                row.assigned_at = datetime.now(UTC)
            return parcel_to_domain(row)
        except IntegrityError as exc:
            raise _map_integrity_error(exc, entity="parcel claim") from exc
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to claim next parcel.") from exc

    async def record_dispatch_command(self, command: DispatchCommand) -> None:
        row = DispatchCommandModel(
            command_id=command.command_id,
            action=command.action,
            parcel_id=command.parcel_id,
            driver_id=command.driver_id,
            issued_at=command.issued_at,
            reason=command.reason,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
        except IntegrityError as exc:
            raise _map_integrity_error(
                exc, entity=f"dispatch command '{command.command_id}'"
            ) from exc
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to record dispatch command.") from exc

    async def list_pending_parcels(self, zone_id: str, limit: int = 100) -> Sequence[Parcel]:
        if limit <= 0:
            raise ValueError("limit must be strictly positive.")
        stmt = (
            select(ParcelModel)
            .where(ParcelModel.zone_id == zone_id, ParcelModel.status == PENDING)
            .order_by(
                ParcelModel.priority.desc(),
                ParcelModel.sla_deadline.asc(),
                ParcelModel.parcel_id.asc(),
            )
            .limit(limit)
        )
        try:
            rows = (await self._session.execute(stmt)).scalars().all()
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to list pending parcels.") from exc
        return [parcel_to_domain(r) for r in rows]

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
        stmt = build_pending_parcels_page_statement(zone_id, capped_limit, after=after)
        try:
            rows = (await self._session.execute(stmt)).scalars().all()
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to paginate pending parcels.") from exc

        has_more = len(rows) > capped_limit
        page_rows = rows[:capped_limit]
        items = tuple(parcel_to_domain(r) for r in page_rows)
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


__all__ = [
    "MAX_PAGE_LIMIT",
    "PostgresDispatchRepository",
    "build_claim_statement",
    "build_parcel_details_statement",
    "build_pending_parcels_page_statement",
    "build_zones_with_pending_statement",
]
