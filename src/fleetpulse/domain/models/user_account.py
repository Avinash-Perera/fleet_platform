"""Persisted user account domain entity (includes the credential hash)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fleetpulse.domain.models._validators import require_non_empty, require_tz_aware
from fleetpulse.domain.models.auth_user import AuthenticatedUser, UserRole


@dataclass(frozen=True, slots=True)
class UserAccount:
    """Immutable stored account. Never leaves the auth boundary: use `to_authenticated_user`."""

    user_id: str
    email: str
    password_hash: str
    role: UserRole
    created_at: datetime
    assigned_zones: frozenset[str] = frozenset()
    scopes: frozenset[str] = frozenset()
    is_active: bool = True

    def __post_init__(self) -> None:
        require_non_empty(self.user_id, "user_id")
        require_non_empty(self.email, "email")
        require_non_empty(self.password_hash, "password_hash")
        if not isinstance(self.role, UserRole):
            raise ValueError("role must be a UserRole member.")
        require_tz_aware(self.created_at, "created_at")

    def to_authenticated_user(self) -> AuthenticatedUser:
        """Project to the credential-free principal (drops `password_hash` and `email`)."""
        return AuthenticatedUser(
            user_id=self.user_id,
            role=self.role,
            assigned_zones=self.assigned_zones,
            scopes=self.scopes,
        )

    def __repr__(self) -> str:
        return (
            f"UserAccount(user_id={self.user_id!r}, email={self.email!r}, "
            f"role={self.role!r}, is_active={self.is_active!r})"
        )


__all__ = ["UserAccount"]
