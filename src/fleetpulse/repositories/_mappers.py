"""ORM -> immutable domain dataclass mappers. ORM objects never cross this boundary."""

from __future__ import annotations

from typing import cast

from fleetpulse.domain.models import (
    DeliveryZone,
    Driver,
    Parcel,
    ParcelDetails,
    ParcelRecord,
    UserAccount,
    UserRole,
)
from fleetpulse.domain.models.parcel_record import ParcelStatus
from fleetpulse.repositories.orm_models import (
    DeliveryZoneModel,
    DriverModel,
    ParcelModel,
    UserModel,
)


def parcel_to_domain(row: ParcelModel) -> Parcel:
    return Parcel(
        parcel_id=row.parcel_id,
        zone_id=row.zone_id,
        weight_kg=row.weight_kg,
        delivery_fee=row.delivery_fee,
        sla_deadline=row.sla_deadline,
        priority=row.priority,
        currency=row.currency,
    )


def parcel_record_to_domain(row: ParcelModel) -> ParcelRecord:
    return ParcelRecord(
        parcel=parcel_to_domain(row),
        status=cast(ParcelStatus, row.status),
        assigned_driver_id=row.assigned_driver_id,
    )


def zone_to_domain(row: DeliveryZoneModel) -> DeliveryZone:
    return DeliveryZone(
        zone_id=row.zone_id,
        name=row.name,
        region=row.region,
        parent_zone_id=row.parent_zone_id,
        sla_target_minutes=row.sla_target_minutes,
    )


def driver_to_domain(row: DriverModel) -> Driver:
    return Driver(
        driver_id=row.driver_id,
        name=row.name,
        zone_id=row.zone_id,
        max_capacity_kg=row.max_capacity_kg,
        active=row.active,
    )


def parcel_details_to_domain(row: ParcelModel) -> ParcelDetails:
    """Requires `zone` (and `assigned_driver`) to be eagerly loaded by the caller."""
    return ParcelDetails(
        parcel=parcel_to_domain(row),
        zone=zone_to_domain(row.zone),
        assigned_driver=(
            driver_to_domain(row.assigned_driver) if row.assigned_driver is not None else None
        ),
        status=row.status,
    )


def user_to_domain(row: UserModel) -> UserAccount:
    return UserAccount(
        user_id=row.user_id,
        email=row.email,
        password_hash=row.password_hash,
        role=UserRole(row.role),
        created_at=row.created_at,
        assigned_zones=frozenset(row.assigned_zones or ()),
        scopes=frozenset(row.scopes or ()),
        is_active=row.is_active,
    )
