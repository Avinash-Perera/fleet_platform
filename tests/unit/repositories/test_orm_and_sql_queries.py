"""Red-team tests: ORM metadata, compiled PostgreSQL SQL, and UserAccount invariants."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import ClauseElement

from fleetpulse.domain.models import AuthenticatedUser, UserAccount, UserRole
from fleetpulse.repositories.orm_models import Base
from fleetpulse.repositories.postgres_dispatch_repo import (
    build_claim_statement,
    build_parcel_details_statement,
    build_pending_parcels_page_statement,
    build_zones_with_pending_statement,
)
from fleetpulse.services.cursor_codec import ParcelCursor

NOW = datetime(2026, 1, 1, tzinfo=UTC)


_PG = postgresql.dialect()  # type: ignore[no-untyped-call]


def _sql(stmt: ClauseElement) -> str:
    return str(stmt.compile(dialect=_PG))


def _fk_targets(table: str) -> set[str]:
    return {str(fk.column) for fk in Base.metadata.tables[table].foreign_keys}


def test_all_five_tables_exist() -> None:
    assert set(Base.metadata.tables) == {
        "users",
        "delivery_zones",
        "drivers",
        "parcels",
        "dispatch_commands",
    }


def test_foreign_keys() -> None:
    assert _fk_targets("delivery_zones") == {"delivery_zones.zone_id"}
    assert _fk_targets("drivers") == {"delivery_zones.zone_id"}
    assert _fk_targets("parcels") == {"delivery_zones.zone_id", "drivers.driver_id"}
    assert _fk_targets("dispatch_commands") == {"parcels.parcel_id", "drivers.driver_id"}
    assert not Base.metadata.tables["users"].foreign_keys


def test_dispatch_queue_partial_index_and_constraints() -> None:
    parcels = Base.metadata.tables["parcels"]
    indexes = {str(i.name): i for i in parcels.indexes}
    assert "ix_parcels_dispatch_queue" not in indexes
    assert "ix_parcels_zone_id" not in indexes
    assert "ix_parcels_assigned_driver_id" in indexes
    idx = indexes["ix_parcels_pending_queue"]
    assert [c.name for c in idx.columns] == ["zone_id", "priority", "sla_deadline", "parcel_id"]
    where_clause = idx.dialect_options["postgresql"]["where"]
    assert where_clause is not None
    compiled_where = str(where_clause.compile(dialect=_PG, compile_kwargs={"literal_binds": True}))
    assert "PENDING" in compiled_where
    checks = {
        str(c.name)
        for c in parcels.constraints
        if isinstance(c.name, str) and c.name.startswith("ck_parcels_")
    }
    assert checks == {
        "ck_parcels_priority_range",
        "ck_parcels_weight_positive",
        "ck_parcels_fee_non_negative",
        "ck_parcels_status_valid",
    }
    assert "created_at" in parcels.c
    assert "assigned_at" in parcels.c


def test_unique_email_index_and_fk_indexes() -> None:
    users = Base.metadata.tables["users"]
    assert any(i.unique and [c.name for c in i.columns] == ["email"] for i in users.indexes)
    parcels = Base.metadata.tables["parcels"]
    assert not parcels.c.zone_id.index
    assert parcels.c.assigned_driver_id.index
    assert Base.metadata.tables["drivers"].c.zone_id.index


def test_claim_statement_uses_skip_locked_and_dispatch_ordering() -> None:
    sql = _sql(build_claim_statement("z1"))
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "ORDER BY parcels.priority DESC, parcels.sla_deadline ASC, parcels.parcel_id ASC" in sql
    assert "LIMIT" in sql
    assert "parcels.status = " in sql


def test_keyset_pagination_statement_contains_expanded_predicate() -> None:
    cursor = ParcelCursor(priority=4, sla_deadline=NOW, parcel_id="P-010", zone_id="z1")
    sql = _sql(build_pending_parcels_page_statement("z1", limit=20, after=cursor))
    assert "parcels.priority <" in sql
    assert "parcels.priority =" in sql
    assert "parcels.sla_deadline >" in sql
    assert "parcels.sla_deadline =" in sql
    assert "parcels.parcel_id >" in sql
    assert "ORDER BY parcels.priority DESC, parcels.sla_deadline ASC, parcels.parcel_id ASC" in sql


def test_zones_with_pending_statement_uses_row_number_and_zone_filter() -> None:
    sql = _sql(build_zones_with_pending_statement(limit_per_zone=10, zone_ids=["CMB-01"]))
    assert "row_number() OVER (PARTITION BY parcels.zone_id" in sql
    assert "parcels.zone_id IN" in sql
    assert "delivery_zones.zone_id IN" in sql


def test_parcel_details_statement_is_single_query_with_left_outer_joins() -> None:
    sql = _sql(build_parcel_details_statement("p1"))
    assert sql.count("LEFT OUTER JOIN") == 2
    assert "LEFT OUTER JOIN delivery_zones AS delivery_zones_1" in sql
    assert "LEFT OUTER JOIN drivers AS drivers_1" in sql
    assert "FOR UPDATE" not in sql


def _account(**overrides: object) -> UserAccount:
    kwargs: dict[str, object] = {
        "user_id": "u1",
        "email": "a@b.lk",
        "password_hash": "$argon2$x",
        "role": UserRole.DISPATCHER,
        "created_at": NOW,
    }
    kwargs.update(overrides)
    return UserAccount(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("field", ["user_id", "email", "password_hash"])
@pytest.mark.parametrize("bad", ["", "   "])
def test_user_account_rejects_blank_fields(field: str, bad: str) -> None:
    with pytest.raises(ValueError):
        _account(**{field: bad})


def test_user_account_rejects_naive_datetime_and_bad_role() -> None:
    with pytest.raises(ValueError):
        _account(created_at=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        _account(role="admin")


def test_user_account_is_frozen() -> None:
    with pytest.raises(AttributeError):
        _account().email = "x@y.z"  # type: ignore[misc]


def test_to_authenticated_user_strips_password_hash() -> None:
    account = _account(assigned_zones=frozenset({"z1"}), scopes=frozenset({"dispatch:write"}))
    principal = account.to_authenticated_user()
    assert isinstance(principal, AuthenticatedUser)
    assert principal == AuthenticatedUser(
        "u1", UserRole.DISPATCHER, frozenset({"z1"}), frozenset({"dispatch:write"})
    )
    assert not hasattr(principal, "password_hash")
    assert "argon2" not in repr(principal)


def test_user_account_repr_does_not_leak_hash() -> None:
    assert "argon2" not in repr(_account())
