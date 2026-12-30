"""Red-team tests: Argon2id, JWT forgery/expiry/revocation, hybrid RBAC + ABAC."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from fleetpulse.config import Settings
from fleetpulse.domain.interfaces import TokenVerifier
from fleetpulse.domain.models import AuthenticatedUser, UserAccount, UserRole
from fleetpulse.exceptions import AuthenticationError, AuthorizationError
from fleetpulse.repositories import InMemoryAsyncCacheAdapter, InMemoryUserRepository
from fleetpulse.services import AuthorizationPolicy, JwtAuthService

SETTINGS = Settings(jwt_secret_key="unit-test-secret-key-0123456789abcdef")
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _user(role: UserRole, *zones: str) -> AuthenticatedUser:
    return AuthenticatedUser(user_id=f"u-{role.value}", role=role, assigned_zones=frozenset(zones))


KANDY = _user(UserRole.DISPATCHER, "KDY-01")
ADMIN = _user(UserRole.ADMIN)
DRIVER = _user(UserRole.DRIVER, "CMB-01")
ANALYST = _user(UserRole.ANALYST)


@pytest.fixture
def svc() -> JwtAuthService:
    return JwtAuthService(SETTINGS, InMemoryAsyncCacheAdapter(), clock=lambda: NOW)


async def _repo_with(svc: JwtAuthService, active: bool = True) -> InMemoryUserRepository:
    repo = InMemoryUserRepository()
    await repo.create_user(
        UserAccount(
            user_id="u1",
            email="Ann@Example.com",
            password_hash=svc.hash_password("s3cret-pass"),
            role=UserRole.DISPATCHER,
            created_at=NOW,
            assigned_zones=frozenset({"CMB-01"}),
            is_active=active,
        )
    )
    return repo


def test_argon2id_hash_and_verify(svc: JwtAuthService) -> None:
    h = svc.hash_password("pw")
    assert h.startswith("$argon2id$")
    assert h != svc.hash_password("pw")  # unique salt
    assert svc.verify_password("pw", h)
    assert not svc.verify_password("PW", h)
    assert not svc.verify_password("pw", "not-a-hash")


def test_satisfies_token_verifier_protocol(svc: JwtAuthService) -> None:
    assert isinstance(svc, TokenVerifier)


async def test_authenticate_success(svc: JwtAuthService) -> None:
    user = await svc.authenticate("ann@example.com", "s3cret-pass", await _repo_with(svc))
    assert user.user_id == "u1"
    assert user.assigned_zones == frozenset({"CMB-01"})


@pytest.mark.parametrize(
    ("email", "password", "active"),
    [
        ("ann@example.com", "wrong", True),
        ("ghost@example.com", "s3cret-pass", True),
        ("ann@example.com", "s3cret-pass", False),
    ],
)
async def test_authenticate_failures_are_indistinguishable(
    svc: JwtAuthService, email: str, password: str, active: bool
) -> None:
    repo = await _repo_with(svc, active)
    with pytest.raises(AuthenticationError) as exc:
        await svc.authenticate(email, password, repo)
    assert str(exc.value) == "Invalid credentials."


def test_jwt_round_trip(svc: JwtAuthService) -> None:
    user = AuthenticatedUser("u1", UserRole.DISPATCHER, frozenset({"B", "A"}), frozenset({"read"}))
    token, ttl = svc.create_access_token(user)
    assert ttl == SETTINGS.jwt_access_token_expire_minutes * 60
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["zones"] == ["A", "B"]
    assert len(claims["jti"]) == 32
    assert svc.verify_access_token(token) == user


def test_expired_token_rejected() -> None:
    clock = [NOW]
    svc = JwtAuthService(SETTINGS, clock=lambda: clock[0])
    token, ttl = svc.create_access_token(ADMIN)
    clock[0] = NOW + timedelta(seconds=ttl)
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(token)


def test_wrong_secret_and_tampering_rejected(svc: JwtAuthService) -> None:
    other = JwtAuthService(
        Settings(jwt_secret_key="another-secret-key-0123456789abc"), clock=lambda: NOW
    )
    forged, _ = other.create_access_token(ADMIN)
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(forged)
    token, _ = svc.create_access_token(KANDY)
    head, body, sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    claims["role"] = "admin"
    evil = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(f"{head}.{evil}.{sig}")


@pytest.mark.parametrize("token", ["", "garbage", "a.b.c", "a.b"])
def test_malformed_token_rejected(svc: JwtAuthService, token: str) -> None:
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(token)


def test_alg_none_and_missing_claims_rejected(svc: JwtAuthService) -> None:
    none_token = jwt.encode({"sub": "x", "role": "admin"}, None, algorithm="none")
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(none_token)
    partial = jwt.encode(
        {"sub": "x", "exp": int(NOW.timestamp()) + 100},
        SETTINGS.jwt_secret_key,
        algorithm="HS256",
    )
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(partial)


def test_bad_role_claim_rejected(svc: JwtAuthService) -> None:
    claims = {
        "sub": "x", "role": "root", "zones": [], "scopes": [], "jti": "j",
        "iat": int(NOW.timestamp()), "exp": int(NOW.timestamp()) + 100,
    }  # fmt: skip
    token = jwt.encode(claims, SETTINGS.jwt_secret_key, algorithm="HS256")
    with pytest.raises(AuthenticationError):
        svc.verify_access_token(token)


async def test_jti_revocation(svc: JwtAuthService) -> None:
    token, ttl = svc.create_access_token(ADMIN)
    jti = svc.extract_jti(token)
    assert not await svc.is_token_revoked(jti)
    assert (await svc.verify_active_token(token)) == ADMIN
    await svc.revoke_token(jti, ttl)
    assert await svc.is_token_revoked(jti)
    with pytest.raises(AuthenticationError):
        await svc.verify_active_token(token)


async def test_user_level_revocation_rejects_older_tokens() -> None:
    clock = [NOW]
    cache = InMemoryAsyncCacheAdapter()
    svc = JwtAuthService(SETTINGS, cache, clock=lambda: clock[0])
    old_token, _ = svc.create_access_token(ADMIN)
    assert await svc.verify_active_token(old_token) == ADMIN
    clock[0] = NOW + timedelta(seconds=5)
    await svc.revoke_all_for_user(ADMIN.user_id)
    with pytest.raises(AuthenticationError):
        await svc.verify_active_token(old_token)
    clock[0] = NOW + timedelta(seconds=6)
    fresh_token, _ = svc.create_access_token(ADMIN)
    assert await svc.verify_active_token(fresh_token) == ADMIN


async def test_argon2_verify_runs_off_event_loop(
    svc: JwtAuthService, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import threading

    seen_threads: list[int] = []
    real_verify = svc.verify_password

    def spy_verify(plain: str, password_hash: str) -> bool:
        seen_threads.append(threading.get_ident())
        return real_verify(plain, password_hash)

    monkeypatch.setattr(svc, "verify_password", spy_verify)
    pw_hash = await svc.hash_password_async("pw")
    assert await svc.verify_password_async("pw", pw_hash) is True
    assert seen_threads
    assert seen_threads[0] != threading.get_ident()
    # Ensure to_thread was actually awaited while the loop stayed free.
    assert asyncio.get_running_loop().is_running()


async def test_revocation_without_cache_is_noop() -> None:
    svc = JwtAuthService(SETTINGS)
    await svc.revoke_token("j", 10)
    assert not await svc.is_token_revoked("j")


# ---- Hybrid RBAC + ABAC ----
policy = AuthorizationPolicy()


@pytest.mark.parametrize(
    "check",
    [
        policy.authorize_parcel_create,
        policy.authorize_parcel_read,
        policy.authorize_dispatch_claim,
        policy.authorize_triage,
        policy.authorize_optimize,
    ],
)
def test_kandy_dispatcher_blocked_from_colombo(check: object) -> None:
    assert callable(check)
    with pytest.raises(AuthorizationError):
        check(KANDY, "CMB-01")
    check(KANDY, "KDY-01")  # own zone is fine
    check(ADMIN, "CMB-01")


@pytest.mark.parametrize("user", [DRIVER, ANALYST])
def test_driver_and_analyst_blocked_from_triage_and_optimize(user: AuthenticatedUser) -> None:
    for zone in ("CMB-01", None):
        with pytest.raises(AuthorizationError):
            policy.authorize_triage(user, zone)
    with pytest.raises(AuthorizationError):
        policy.authorize_optimize(user, "CMB-01")


def test_triage_without_zone_allows_dispatcher_and_admin() -> None:
    policy.authorize_triage(KANDY, None)
    policy.authorize_triage(ADMIN, None)


def test_parcel_read_matrix() -> None:
    policy.authorize_parcel_read(ANALYST, "CMB-01")
    policy.authorize_parcel_read(DRIVER, "CMB-01")
    with pytest.raises(AuthorizationError):
        policy.authorize_parcel_read(DRIVER, "KDY-01")
    with pytest.raises(AuthorizationError):
        policy.authorize_parcel_create(DRIVER, "CMB-01")


def test_pipeline_service_and_empty_zones_denied_everywhere() -> None:
    svc_user = _user(UserRole.PIPELINE_SERVICE, "CMB-01")
    with pytest.raises(AuthorizationError):
        policy.authorize_parcel_read(svc_user, "CMB-01")
    with pytest.raises(AuthorizationError):
        policy.require_zone_access(_user(UserRole.DISPATCHER), "CMB-01")
