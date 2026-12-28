"""SQLAlchemy 2.0 declarative ORM tables (private to the repositories layer)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base holding the shared `MetaData` used by Alembic."""


class UserModel(Base):
    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32))
    assigned_zones: Mapped[list[str]] = mapped_column(JSON, default=list)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DeliveryZoneModel(Base):
    __tablename__ = "delivery_zones"

    zone_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    region: Mapped[str] = mapped_column(String(128))
    parent_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("delivery_zones.zone_id"), index=True, default=None
    )
    sla_target_minutes: Mapped[int] = mapped_column(default=120)

    parcels: Mapped[list[ParcelModel]] = relationship(
        back_populates="zone",
        order_by="(ParcelModel.priority.desc(), ParcelModel.sla_deadline.asc())",
    )
    drivers: Mapped[list[DriverModel]] = relationship(back_populates="zone")


class DriverModel(Base):
    __tablename__ = "drivers"

    driver_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    zone_id: Mapped[str] = mapped_column(ForeignKey("delivery_zones.zone_id"), index=True)
    max_capacity_kg: Mapped[float]
    active: Mapped[bool] = mapped_column(default=True)

    zone: Mapped[DeliveryZoneModel] = relationship(back_populates="drivers")


class ParcelModel(Base):
    __tablename__ = "parcels"
    __table_args__ = (
        # Matches the dispatch WHERE/ORDER BY so SKIP LOCKED claims are index range scans.
        Index("ix_parcels_dispatch_queue", "zone_id", "status", "priority", "sla_deadline"),
    )

    parcel_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    zone_id: Mapped[str] = mapped_column(ForeignKey("delivery_zones.zone_id"), index=True)
    weight_kg: Mapped[float]
    delivery_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="LKR")
    priority: Mapped[int] = mapped_column(default=1)
    sla_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    assigned_driver_id: Mapped[str | None] = mapped_column(
        ForeignKey("drivers.driver_id"), default=None
    )

    zone: Mapped[DeliveryZoneModel] = relationship(back_populates="parcels")
    assigned_driver: Mapped[DriverModel | None] = relationship()


class DispatchCommandModel(Base):
    __tablename__ = "dispatch_commands"

    command_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    action: Mapped[str] = mapped_column(String(16))
    parcel_id: Mapped[str] = mapped_column(ForeignKey("parcels.parcel_id"), index=True)
    driver_id: Mapped[str] = mapped_column(ForeignKey("drivers.driver_id"), index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(512), default="")


__all__ = [
    "Base",
    "DeliveryZoneModel",
    "DispatchCommandModel",
    "DriverModel",
    "ParcelModel",
    "UserModel",
]
