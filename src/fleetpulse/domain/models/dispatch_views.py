"""Read models produced by JOIN queries (re-exported from their 1-class modules)."""

from __future__ import annotations

from fleetpulse.domain.models.parcel_details import ParcelDetails
from fleetpulse.domain.models.zone_pending_summary import ZonePendingSummary

__all__ = ["ParcelDetails", "ZonePendingSummary"]
