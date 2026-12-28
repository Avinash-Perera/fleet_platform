"""Red-team tests: ORM metadata, compiled PostgreSQL SQL, and UserAccount invariants."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import Select

from fleetpulse.domain.models import AuthenticatedUser, UserAccount, UserRole
from fleetpulse.repositories.orm_models import Base
from fleetpulse.repositories.postgres_dispatch_repo import (
    build_claim_statement,
    build_parcel_details_statement,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


_PG = postgresql.dialect()  # type: ignore[no-untyped-call]


def _sql(stmt: Select[object]) -> str:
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


def test_dispatch_queue_composite_index_column_order() -> None:
    indexes = {str(i.name): i for i in Base.metadata.tables["parcels"].indexes}
    idx = indexes["ix_parcels_dispatch_queue"]
    assert [c.name for c in idx.columns] == ["zone_id", "status", "priority", "sla_deadline"]


def test_unique_email_index_and_fk_indexes() -> None:
    users = Base.metadata.tables["users"]
    assert any(i.unique and [c.name for c in i.columns] == ["email"] for i in users.indexes)
    parcels = Base.metadata.tables["parcels"]
    assert parcels.c.zone_id.index
    assert Base.metadata.tables["drivers"].c.zone_id.index


def test_claim_statement_uses_skip_locked_and_dispatch_ordering() -> None:
    sql = _sql(build_claim_statement("z1"))
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "ORDER BY parcels.priority DESC, parcels.sla_deadline ASC" in sql
    assert "LIMIT" in sql
    assert "parcels.status = " in sql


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
