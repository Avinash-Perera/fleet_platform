"""Red-team tests for Pydantic DTOs, auth domain contracts, and Settings."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from fleetpulse.config import Settings, get_settings
from fleetpulse.domain import AuthenticatedUser, Parcel, TokenVerifier, UserRole
from fleetpulse.exceptions import AuthenticationError, AuthorizationError, FleetPulseError
from fleetpulse.schemas import (
    ClaimParcelRequest,
    CreateParcelRequest,
    IncidentSeverity,
    IncidentTriageRequest,
    LoginRequest,
    ParcelResponse,
    PayloadOptimizeRequest,
    TriageReportResponse,
)

AWARE = "2026-12-28T10:00:00+05:30"


def _parcel_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "parcel_id": "P-1",
        "zone_id": "Z-1",
        "weight_kg": 2.5,
        "delivery_fee": "450.00",
        "sla_deadline": AWARE,
        "priority": 3,
        "currency": "LKR",
    }
    base.update(overrides)
    return base


REQUEST_CASES: list[tuple[type[BaseModel], dict[str, Any]]] = [
    (LoginRequest, {"username": "a", "password": "b"}),
    (CreateParcelRequest, _parcel_payload()),
    (ClaimParcelRequest, {"driver_id": "D-1"}),
    (PayloadOptimizeRequest, {"zone_id": "Z-1", "max_capacity_kg": 100.0}),
    (IncidentTriageRequest, {"description": "Flooded road"}),
]


@pytest.mark.parametrize(("model", "payload"), REQUEST_CASES)
def test_valid_payloads_accepted(model: type[BaseModel], payload: dict[str, Any]) -> None:
    model.model_validate(payload)


@pytest.mark.parametrize(("model", "payload"), REQUEST_CASES)
def test_unknown_fields_rejected(model: type[BaseModel], payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({**payload, "is_admin": True})


def test_blank_strings_rejected_after_strip() -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(parcel_id="   "))
    with pytest.raises(ValidationError):
        ClaimParcelRequest.model_validate({"driver_id": ""})
    with pytest.raises(ValidationError):
        LoginRequest.model_validate({"username": "  ", "password": "x"})
    with pytest.raises(ValidationError):
        IncidentTriageRequest.model_validate({"description": "   "})


def test_whitespace_is_stripped() -> None:
    req = CreateParcelRequest.model_validate(_parcel_payload(parcel_id="  P-9  "))
    assert req.parcel_id == "P-9"


@pytest.mark.parametrize("weight", [0, -1.5, float("nan"), float("inf")])
def test_invalid_weight_rejected(weight: float) -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(weight_kg=weight))


@pytest.mark.parametrize("fee", ["-0.01", "NaN", "Infinity"])
def test_invalid_fee_rejected(fee: str) -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(delivery_fee=fee))


def test_zero_fee_allowed_and_decimal_exact() -> None:
    assert CreateParcelRequest.model_validate(_parcel_payload(delivery_fee="0")).delivery_fee == 0
    req = CreateParcelRequest.model_validate(_parcel_payload(delivery_fee="0.10"))
    assert req.delivery_fee == Decimal("0.10")


@pytest.mark.parametrize("priority", [0, 6, -1])
def test_invalid_priority_rejected(priority: int) -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(priority=priority))


@pytest.mark.parametrize("currency", ["lkr", "LK", "LKRR", "L1R", "", "LK "])
def test_invalid_currency_rejected(currency: str) -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(currency=currency))


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(sla_deadline="2026-12-28T10:00:00"))
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(sla_deadline=datetime(2026, 12, 28)))


def test_password_not_leaked_in_repr() -> None:
    req = LoginRequest.model_validate({"username": "u", "password": "hunter2"})
    assert "hunter2" not in repr(req)


def test_triage_response_fields() -> None:
    resp = TriageReportResponse(
        severity=IncidentSeverity.HIGH,
        summary="Road blocked",
        cited_sop_ids=["SOP-1"],
        recommended_actions=["Reroute"],
        used_fallback_rule=True,
    )
    assert resp.used_fallback_rule is True
    with pytest.raises(ValidationError):
        IncidentTriageRequest.model_validate(
            {"description": "x", "reported_severity": "apocalypse"}
        )


def test_parcel_response_from_domain_round_trip() -> None:
    parcel = Parcel(
        parcel_id="P-7",
        zone_id="Z-2",
        weight_kg=12.25,
        delivery_fee=Decimal("1234.50"),
        sla_deadline=datetime(2026, 12, 30, 8, 0, tzinfo=UTC),
        priority=5,
        currency="LKR",
    )
    resp = ParcelResponse.from_domain(parcel)
    restored = ParcelResponse.model_validate_json(resp.model_dump_json())
    assert restored == resp
    assert restored.status == "PENDING"
    assert restored.assigned_driver_id is None
    assert restored.to_parcel() == parcel


def test_authenticated_user_immutable_and_hashable() -> None:
    user = AuthenticatedUser(
        user_id="u1", role=UserRole.DISPATCHER, assigned_zones=frozenset({"Z1"})
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        user.user_id = "u2"  # type: ignore[misc]
    assert hash(user) == hash(
        AuthenticatedUser(user_id="u1", role=UserRole.DISPATCHER, assigned_zones=frozenset({"Z1"}))
    )
    assert len({user, user}) == 1


@pytest.mark.parametrize("bad_id", ["", "   "])
def test_authenticated_user_rejects_blank_id(bad_id: str) -> None:
    with pytest.raises(ValueError):
        AuthenticatedUser(user_id=bad_id, role=UserRole.ADMIN)


def test_authenticated_user_rejects_blank_zone_and_bad_role() -> None:
    with pytest.raises(ValueError):
        AuthenticatedUser(user_id="u", role=UserRole.DRIVER, assigned_zones=frozenset({" "}))
    with pytest.raises(ValueError):
        AuthenticatedUser(user_id="u", role="root")  # type: ignore[arg-type]


def test_token_verifier_protocol_and_exceptions() -> None:
    class Fake:
        def verify_access_token(self, token: str) -> AuthenticatedUser:
            return AuthenticatedUser(user_id=token, role=UserRole.ANALYST)

    assert isinstance(Fake(), TokenVerifier)
    assert not isinstance(object(), TokenVerifier)
    assert issubclass(AuthenticationError, FleetPulseError)
    assert issubclass(AuthorizationError, FleetPulseError)


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings()
    assert settings.jwt_algorithm == "HS256"
    assert settings.database_url.startswith("postgresql+asyncpg://")


def test_settings_env_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FLEETPULSE_ENVIRONMENT", "production")
    monkeypatch.setenv("FLEETPULSE_JWT_SECRET_KEY", "prod-secret-key-with-at-least-32-bytes!!")
    monkeypatch.setenv("FLEETPULSE_RATE_LIMIT_REQUESTS", "7")
    monkeypatch.setenv("FLEETPULSE_REDIS_URL", "redis://cache:6379/1")
    settings = Settings()
    assert settings.environment == "production"
    assert settings.rate_limit_requests == 7
    assert settings.redis_url == "redis://cache:6379/1"


def test_settings_rejects_weak_or_default_jwt_secret_outside_local(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FLEETPULSE_ENVIRONMENT", "production")
    with pytest.raises(ValidationError):
        Settings()
    monkeypatch.setenv("FLEETPULSE_JWT_SECRET_KEY", "short-custom-secret-24!!")
    with pytest.raises(ValidationError):
        Settings()
    monkeypatch.setenv("FLEETPULSE_JWT_SECRET_KEY", "a" * 32)
    assert Settings().environment == "production"


def test_settings_rejects_invalid_jwt_algorithm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FLEETPULSE_JWT_ALGORITHM", "none")
    with pytest.raises(ValidationError):
        Settings()


def test_nul_byte_rejected_in_schemas() -> None:
    with pytest.raises(ValidationError):
        CreateParcelRequest.model_validate(_parcel_payload(parcel_id="P\x001"))
    with pytest.raises(ValidationError):
        IncidentTriageRequest.model_validate({"description": "bad\x00desc"})


def test_settings_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FLEETPULSE_RATE_LIMIT_REQUESTS", "0")
    with pytest.raises(ValidationError):
        Settings()


def test_get_settings_cached(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()
