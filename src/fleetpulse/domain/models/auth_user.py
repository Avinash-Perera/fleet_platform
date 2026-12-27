"""Authenticated principal domain entity and role enumeration."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from fleetpulse.domain.models._validators import require_non_empty


class UserRole(StrEnum):
    """Role-based access control roles."""

    ADMIN = "admin"
    DISPATCHER = "dispatcher"
    DRIVER = "driver"
    ANALYST = "analyst"
    PIPELINE_SERVICE = "pipeline_service"


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Immutable, hashable principal resolved from a verified access token."""

    user_id: str
    role: UserRole
    assigned_zones: frozenset[str] = frozenset()
    scopes: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        require_non_empty(self.user_id, "user_id")
        if not isinstance(self.role, UserRole):
            raise ValueError("role must be a UserRole member.")
        for zone in self.assigned_zones:
            require_non_empty(zone, "assigned_zones entry")
        for scope in self.scopes:
            require_non_empty(scope, "scopes entry")


__all__ = ["AuthenticatedUser", "UserRole"]
