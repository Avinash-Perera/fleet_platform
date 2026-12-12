"""DispatchCommand domain entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fleetpulse.domain.models._validators import require_non_empty, require_tz_aware

_VALID_ACTIONS: frozenset[str] = frozenset({"ASSIGN", "UNASSIGN", "REROUTE", "CANCEL"})


@dataclass(frozen=True, slots=True)
class DispatchCommand:
    """An auditable, undoable dispatcher action executed against a parcel and driver."""

    command_id: str
    action: str
    parcel_id: str
    driver_id: str
    issued_at: datetime
    reason: str = ""

    def __post_init__(self) -> None:
        require_non_empty(self.command_id, "command_id")
        if self.action not in _VALID_ACTIONS:
            valid = ", ".join(sorted(_VALID_ACTIONS))
            raise ValueError(f"action must be one of: {valid}.")
        require_non_empty(self.parcel_id, "parcel_id")
        require_non_empty(self.driver_id, "driver_id")
        require_tz_aware(self.issued_at, "issued_at")


__all__ = ["DispatchCommand"]
