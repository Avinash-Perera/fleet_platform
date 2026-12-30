"""Hybrid RBAC (role) + ABAC (zone attribute) authorization policy."""

from __future__ import annotations

from collections.abc import Collection

from fleetpulse.domain.models import AuthenticatedUser, UserRole
from fleetpulse.exceptions import AuthorizationError

_DENIED = "Access denied."


class AuthorizationPolicy:
    """Stateless, deny-by-default permission checks. Raises `AuthorizationError`."""

    def require_roles(self, user: AuthenticatedUser, allowed_roles: Collection[UserRole]) -> None:
        if user.role not in allowed_roles:
            raise AuthorizationError(_DENIED)

    def require_zone_access(self, user: AuthenticatedUser, zone_id: str) -> None:
        """ADMIN spans all zones; everyone else needs `zone_id` in `assigned_zones`."""
        if user.role is UserRole.ADMIN:
            return
        if zone_id not in user.assigned_zones:
            raise AuthorizationError(_DENIED)

    def _role_and_zone(
        self, user: AuthenticatedUser, roles: Collection[UserRole], zone_id: str
    ) -> None:
        self.require_roles(user, roles)
        self.require_zone_access(user, zone_id)

    def authorize_parcel_create(self, user: AuthenticatedUser, zone_id: str) -> None:
        self._role_and_zone(user, (UserRole.ADMIN, UserRole.DISPATCHER), zone_id)

    def authorize_parcel_read(self, user: AuthenticatedUser, zone_id: str) -> None:
        self.require_roles(
            user, (UserRole.ADMIN, UserRole.ANALYST, UserRole.DISPATCHER, UserRole.DRIVER)
        )
        if user.role is UserRole.ANALYST:
            return  # analysts are read-only across all zones
        self.require_zone_access(user, zone_id)

    def authorize_ws_subscribe(self, user: AuthenticatedUser, zone_id: str) -> None:
        """WebSocket zone stream subscription uses the same RBAC/ABAC policy as parcel reads."""
        self.authorize_parcel_read(user, zone_id)

    def authorize_dispatch_claim(self, user: AuthenticatedUser, zone_id: str) -> None:
        self._role_and_zone(user, (UserRole.ADMIN, UserRole.DISPATCHER), zone_id)

    def authorize_triage(self, user: AuthenticatedUser, zone_id: str | None) -> None:
        self.require_roles(user, (UserRole.ADMIN, UserRole.DISPATCHER))
        if zone_id is not None:
            self.require_zone_access(user, zone_id)

    def authorize_optimize(self, user: AuthenticatedUser, zone_id: str) -> None:
        self._role_and_zone(user, (UserRole.ADMIN, UserRole.DISPATCHER), zone_id)


__all__ = ["AuthorizationPolicy"]
