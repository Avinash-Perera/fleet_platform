"""TokenVerifier SOLID Protocol interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from fleetpulse.domain.models.auth_user import AuthenticatedUser


@runtime_checkable
class TokenVerifier(Protocol):
    """Access-token verification contract (JWT today, any IdP tomorrow)."""

    def verify_access_token(self, token: str) -> AuthenticatedUser:
        """Return the principal for `token`, or raise `AuthenticationError`."""
        ...


__all__ = ["TokenVerifier"]
