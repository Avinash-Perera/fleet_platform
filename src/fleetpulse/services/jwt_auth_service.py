"""Stateless JWT issuance/verification, Argon2id password hashing and `jti` revocation."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash

from fleetpulse.config import Settings
from fleetpulse.domain.interfaces import AsyncCacheProvider, UserRepository
from fleetpulse.domain.models import AuthenticatedUser, UserRole
from fleetpulse.exceptions import AuthenticationError

_GENERIC_AUTH_FAILURE = "Invalid credentials."
_INVALID_TOKEN = "Invalid or expired access token."
_REQUIRED_CLAIMS = ["sub", "role", "zones", "scopes", "jti", "iat", "exp"]
_REVOKED_PREFIX = "revoked:jti:"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class JwtAuthService:
    """Argon2id credential checks + HS-signed access tokens (structural `TokenVerifier`)."""

    def __init__(
        self,
        settings: Settings,
        cache: AsyncCacheProvider | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._cache = cache
        self._clock = clock or _utc_now
        self._hasher = PasswordHash.recommended()
        # Verified against when the email is unknown so both paths cost one Argon2 verify.
        self._dummy_hash = self._hasher.hash(uuid.uuid4().hex)

    def hash_password(self, plain: str) -> str:
        """Return an Argon2id hash (random salt embedded)."""
        return self._hasher.hash(plain)

    def verify_password(self, plain: str, password_hash: str) -> bool:
        """Constant-time verify; malformed hashes yield `False`, never an exception."""
        try:
            return self._hasher.verify(plain, password_hash)
        except Exception:
            return False

    async def authenticate(
        self, email: str, plain_password: str, user_repo: UserRepository
    ) -> AuthenticatedUser:
        """Authenticate or raise a single generic `AuthenticationError` (no enumeration)."""
        account = await user_repo.get_by_email(email)
        if account is None:
            self.verify_password(plain_password, self._dummy_hash)
            raise AuthenticationError(_GENERIC_AUTH_FAILURE)
        password_ok = self.verify_password(plain_password, account.password_hash)
        if not (password_ok and account.is_active):
            raise AuthenticationError(_GENERIC_AUTH_FAILURE)
        return account.to_authenticated_user()

    def create_access_token(self, user: AuthenticatedUser) -> tuple[str, int]:
        """Sign a JWT; returns `(token, expires_in_seconds)`."""
        now = self._clock()
        expires_in = self._settings.jwt_access_token_expire_minutes * 60
        claims: dict[str, Any] = {
            "sub": user.user_id,
            "role": user.role.value,
            "zones": sorted(user.assigned_zones),
            "scopes": sorted(user.scopes),
            "jti": uuid.uuid4().hex,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
        }
        token = jwt.encode(
            claims, self._settings.jwt_secret_key, algorithm=self._settings.jwt_algorithm
        )
        return token, expires_in

    def _decode(self, token: str) -> dict[str, Any]:
        try:
            # Expiry is checked against the injected clock below, so PyJWT's wall-clock
            # checks are disabled. The algorithm allow-list blocks `alg=none` downgrades.
            claims: dict[str, Any] = jwt.decode(
                token,
                self._settings.jwt_secret_key,
                algorithms=[self._settings.jwt_algorithm],
                options={
                    "require": _REQUIRED_CLAIMS,
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError as exc:
            raise AuthenticationError(_INVALID_TOKEN) from exc
        exp = claims["exp"]
        if isinstance(exp, bool) or not isinstance(exp, int | float):
            raise AuthenticationError(_INVALID_TOKEN)
        if self._clock().timestamp() >= exp:
            raise AuthenticationError(_INVALID_TOKEN)
        return claims

    def verify_access_token(self, token: str) -> AuthenticatedUser:
        """Validate signature, expiry and claim shape; return the immutable principal."""
        claims = self._decode(token)
        zones, scopes = claims["zones"], claims["scopes"]
        if not isinstance(zones, list) or not isinstance(scopes, list):
            raise AuthenticationError(_INVALID_TOKEN)
        try:
            return AuthenticatedUser(
                user_id=claims["sub"],
                role=UserRole(claims["role"]),
                assigned_zones=frozenset(zones),
                scopes=frozenset(scopes),
            )
        except (ValueError, TypeError) as exc:
            raise AuthenticationError(_INVALID_TOKEN) from exc

    def extract_jti(self, token: str) -> str:
        """Return the verified `jti` of a valid token (for logout/revocation)."""
        return str(self._decode(token)["jti"])

    async def revoke_token(self, jti: str, ttl_seconds: int) -> None:
        """Denylist `jti` until the token would have expired anyway."""
        if self._cache is None or ttl_seconds <= 0:
            return
        await self._cache.put(f"{_REVOKED_PREFIX}{jti}", "1", ttl_seconds)

    async def is_token_revoked(self, jti: str) -> bool:
        if self._cache is None:
            return False
        return await self._cache.get(f"{_REVOKED_PREFIX}{jti}") is not None

    async def verify_active_token(self, token: str) -> AuthenticatedUser:
        """Verify the token and reject it if its `jti` was revoked."""
        user = self.verify_access_token(token)
        if await self.is_token_revoked(self.extract_jti(token)):
            raise AuthenticationError(_INVALID_TOKEN)
        return user


__all__ = ["JwtAuthService"]
