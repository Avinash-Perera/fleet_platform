"""Stateless JWT issuance/verification, Argon2id password hashing and revocation."""

from __future__ import annotations

import asyncio
import hashlib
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
_REVOKED_HASH_PREFIX = "revoked:jti_hash:"
_USER_REVOKED_AFTER_PREFIX = "user_revoked_after:"

# Shared Argon2id hasher and precomputed dummy hash so construction never blocks the event loop.
_HASH_ENGINE = PasswordHash.recommended()
_DUMMY_HASH = _HASH_ENGINE.hash(uuid.uuid4().hex)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def hash_jti(jti: str) -> str:
    """Return SHA-256 hex digest of a JWT ID (stored in WS tickets instead of raw `jti`)."""
    return hashlib.sha256(jti.encode("utf-8")).hexdigest()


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
        self._hasher = _HASH_ENGINE
        self._dummy_hash = _DUMMY_HASH

    def hash_password(self, plain: str) -> str:
        """Return an Argon2id hash (random salt embedded). Sync helper for CLI scripts."""
        return self._hasher.hash(plain)

    def verify_password(self, plain: str, password_hash: str) -> bool:
        """Constant-time verify; malformed hashes yield `False`, never an exception."""
        try:
            return self._hasher.verify(plain, password_hash)
        except Exception:
            return False

    async def hash_password_async(self, plain: str) -> str:
        """Run CPU/memory-heavy Argon2id hashing off the asyncio event loop."""
        return await asyncio.to_thread(self.hash_password, plain)

    async def verify_password_async(self, plain: str, password_hash: str) -> bool:
        """Run CPU/memory-heavy Argon2id verification off the asyncio event loop."""
        return await asyncio.to_thread(self.verify_password, plain, password_hash)

    async def authenticate(
        self, email: str, plain_password: str, user_repo: UserRepository
    ) -> AuthenticatedUser:
        """Authenticate or raise a single generic `AuthenticationError` (no enumeration)."""
        account = await user_repo.get_by_email(email)
        if account is None:
            await self.verify_password_async(plain_password, self._dummy_hash)
            raise AuthenticationError(_GENERIC_AUTH_FAILURE)
        password_ok = await self.verify_password_async(plain_password, account.password_hash)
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
        iat = claims["iat"]
        if isinstance(exp, bool) or not isinstance(exp, int | float):
            raise AuthenticationError(_INVALID_TOKEN)
        if isinstance(iat, bool) or not isinstance(iat, int | float):
            raise AuthenticationError(_INVALID_TOKEN)
        if self._clock().timestamp() >= exp:
            raise AuthenticationError(_INVALID_TOKEN)
        return claims

    @staticmethod
    def _principal_from_claims(claims: dict[str, Any]) -> AuthenticatedUser:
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

    def verify_access_token(self, token: str) -> AuthenticatedUser:
        """Validate signature, expiry and claim shape; return the immutable principal."""
        return self._principal_from_claims(self._decode(token))

    def extract_jti(self, token: str) -> str:
        """Return the verified `jti` of a valid token (for logout/revocation)."""
        return str(self._decode(token)["jti"])

    def now_timestamp(self) -> float:
        """Return the current timestamp from the service's injected clock."""
        return self._clock().timestamp()

    def extract_token_exp(self, token: str) -> int:
        """Return the verified `exp` Unix timestamp of a valid token."""
        return int(self._decode(token)["exp"])

    def extract_token_metadata(self, token: str) -> tuple[AuthenticatedUser, str, int, int]:
        """Return `(principal, jti, iat, remaining_ttl_seconds)` for a verified token."""
        claims = self._decode(token)
        principal = self._principal_from_claims(claims)
        jti = str(claims["jti"])
        iat = int(claims["iat"])
        remaining_ttl = max(0, int(claims["exp"] - self._clock().timestamp()))
        return principal, jti, iat, remaining_ttl

    async def revoke_token(self, jti: str, ttl_seconds: int) -> None:
        """Denylist `jti` (and its SHA-256 hash) until the token would have expired anyway."""
        if self._cache is None or ttl_seconds <= 0:
            return
        await self._cache.put(f"{_REVOKED_PREFIX}{jti}", "1", ttl_seconds)
        await self._cache.put(f"{_REVOKED_HASH_PREFIX}{hash_jti(jti)}", "1", ttl_seconds)

    async def revoke_all_for_user(self, user_id: str) -> None:
        """Invalidate every token issued before `now` for `user_id`."""
        if self._cache is None:
            return
        ttl_seconds = self._settings.jwt_access_token_expire_minutes * 60
        cutoff = str(self._clock().timestamp())
        await self._cache.put(f"{_USER_REVOKED_AFTER_PREFIX}{user_id}", cutoff, ttl_seconds)

    async def is_token_revoked(self, jti: str) -> bool:
        if self._cache is None:
            return False
        return await self._cache.get(f"{_REVOKED_PREFIX}{jti}") is not None

    async def is_jti_hash_revoked(self, jti_digest: str) -> bool:
        if self._cache is None:
            return False
        return await self._cache.get(f"{_REVOKED_HASH_PREFIX}{jti_digest}") is not None

    async def is_user_token_revoked_by_timestamp(self, user_id: str, iat: int | float) -> bool:
        if self._cache is None:
            return False
        raw = await self._cache.get(f"{_USER_REVOKED_AFTER_PREFIX}{user_id}")
        if raw is None:
            return False
        try:
            revoked_after = float(raw)
        except ValueError:
            return True  # fail closed on corrupt revocation marker
        return float(iat) <= revoked_after

    async def verify_active_token(self, token: str) -> AuthenticatedUser:
        """Verify the token and reject if its `jti` or user generation was revoked."""
        user, jti, iat, _ = self.extract_token_metadata(token)
        if await self.is_token_revoked(jti):
            raise AuthenticationError(_INVALID_TOKEN)
        if await self.is_user_token_revoked_by_timestamp(user.user_id, iat):
            raise AuthenticationError(_INVALID_TOKEN)
        return user


__all__ = ["JwtAuthService", "hash_jti"]
