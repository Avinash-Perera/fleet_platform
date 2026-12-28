"""Initial schema: users, delivery_zones, drivers, parcels, dispatch_commands.

Revision ID: 0001
Revises:
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("assigned_zones", sa.JSON(), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "delivery_zones",
        sa.Column("zone_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("region", sa.String(128), nullable=False),
        sa.Column(
            "parent_zone_id",
            sa.String(64),
            sa.ForeignKey("delivery_zones.zone_id"),
            nullable=True,
        ),
        sa.Column("sla_target_minutes", sa.Integer(), nullable=False),
    )
    op.create_index("ix_delivery_zones_parent_zone_id", "delivery_zones", ["parent_zone_id"])

    op.create_table(
        "drivers",
        sa.Column("driver_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column(
            "zone_id", sa.String(64), sa.ForeignKey("delivery_zones.zone_id"), nullable=False
        ),
        sa.Column("max_capacity_kg", sa.Float(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_drivers_zone_id", "drivers", ["zone_id"])

    op.create_table(
        "parcels",
        sa.Column("parcel_id", sa.String(64), primary_key=True),
        sa.Column(
            "zone_id", sa.String(64), sa.ForeignKey("delivery_zones.zone_id"), nullable=False
        ),
        sa.Column("weight_kg", sa.Float(), nullable=False),
        sa.Column("delivery_fee", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("sla_deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column(
            "assigned_driver_id",
            sa.String(64),
            sa.ForeignKey("drivers.driver_id"),
            nullable=True,
        ),
    )
    op.create_index("ix_parcels_zone_id", "parcels", ["zone_id"])
    op.create_index(
        "ix_parcels_dispatch_queue",
        "parcels",
        ["zone_id", "status", "priority", "sla_deadline"],
    )

    op.create_table(
        "dispatch_commands",
        sa.Column("command_id", sa.String(64), primary_key=True),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("parcel_id", sa.String(64), sa.ForeignKey("parcels.parcel_id"), nullable=False),
        sa.Column("driver_id", sa.String(64), sa.ForeignKey("drivers.driver_id"), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(512), nullable=False),
    )
    op.create_index("ix_dispatch_commands_parcel_id", "dispatch_commands", ["parcel_id"])
    op.create_index("ix_dispatch_commands_driver_id", "dispatch_commands", ["driver_id"])


def downgrade() -> None:
    op.drop_index("ix_dispatch_commands_driver_id", table_name="dispatch_commands")
    op.drop_index("ix_dispatch_commands_parcel_id", table_name="dispatch_commands")
    op.drop_table("dispatch_commands")
    op.drop_index("ix_parcels_dispatch_queue", table_name="parcels")
    op.drop_index("ix_parcels_zone_id", table_name="parcels")
    op.drop_table("parcels")
    op.drop_index("ix_drivers_zone_id", table_name="drivers")
    op.drop_table("drivers")
    op.drop_index("ix_delivery_zones_parent_zone_id", table_name="delivery_zones")
    op.drop_table("delivery_zones")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
