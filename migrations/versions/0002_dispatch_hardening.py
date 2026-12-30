"""Dispatch hardening: partial sorted index, check constraints, timestamps.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "parcels",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "parcels",
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.drop_index("ix_parcels_dispatch_queue", table_name="parcels")
    op.drop_index("ix_parcels_zone_id", table_name="parcels")
    op.create_index("ix_parcels_assigned_driver_id", "parcels", ["assigned_driver_id"])
    op.create_index(
        "ix_parcels_pending_queue",
        "parcels",
        [
            "zone_id",
            sa.text("priority DESC"),
            sa.text("sla_deadline ASC"),
            sa.text("parcel_id ASC"),
        ],
        postgresql_where=sa.text("status = 'PENDING'"),
    )

    op.create_check_constraint("ck_parcels_priority_range", "parcels", "priority BETWEEN 1 AND 5")
    op.create_check_constraint("ck_parcels_weight_positive", "parcels", "weight_kg > 0")
    op.create_check_constraint("ck_parcels_fee_non_negative", "parcels", "delivery_fee >= 0")
    op.create_check_constraint(
        "ck_parcels_status_valid",
        "parcels",
        "status IN ('PENDING', 'ASSIGNED', 'CANCELLED')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_parcels_status_valid", "parcels", type_="check")
    op.drop_constraint("ck_parcels_fee_non_negative", "parcels", type_="check")
    op.drop_constraint("ck_parcels_weight_positive", "parcels", type_="check")
    op.drop_constraint("ck_parcels_priority_range", "parcels", type_="check")

    op.drop_index("ix_parcels_pending_queue", table_name="parcels")
    op.drop_index("ix_parcels_assigned_driver_id", table_name="parcels")
    op.create_index("ix_parcels_zone_id", "parcels", ["zone_id"])
    op.create_index(
        "ix_parcels_dispatch_queue",
        "parcels",
        ["zone_id", "status", "priority", "sla_deadline"],
    )

    op.drop_column("parcels", "assigned_at")
    op.drop_column("parcels", "created_at")
