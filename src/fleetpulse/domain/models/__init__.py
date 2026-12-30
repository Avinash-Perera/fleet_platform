"""Immutable pure-Python domain entities for FleetPulse.

Each entity resides in its own dedicated module (1 class per file) and is
re-exported here for clean package-level imports.
"""

from __future__ import annotations

from fleetpulse.domain.models.auth_user import AuthenticatedUser, UserRole
from fleetpulse.domain.models.delivery_zone import DeliveryZone
from fleetpulse.domain.models.dispatch_command import DispatchCommand
from fleetpulse.domain.models.driver import Driver
from fleetpulse.domain.models.parcel import Parcel
from fleetpulse.domain.models.parcel_details import ParcelDetails
from fleetpulse.domain.models.parcel_page import ParcelPage
from fleetpulse.domain.models.parcel_record import ParcelRecord
from fleetpulse.domain.models.route_stop import RouteStop
from fleetpulse.domain.models.user_account import UserAccount
from fleetpulse.domain.models.zone_pending_summary import ZonePendingSummary

__all__ = [
    "AuthenticatedUser",
    "DeliveryZone",
    "DispatchCommand",
    "Driver",
    "Parcel",
    "ParcelDetails",
    "ParcelPage",
    "ParcelRecord",
    "RouteStop",
    "UserAccount",
    "UserRole",
    "ZonePendingSummary",
]
