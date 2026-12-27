"""Pure-Python algorithmic and data-structure core for FleetPulse.

Each data structure resides in its own dedicated module (1 class per file)
with zero web or database framework dependencies.
"""

from __future__ import annotations

from fleetpulse.dsa_core.log_stream_merger import LogStreamMerger, TelemetryEvent
from fleetpulse.dsa_core.lru_cache import DoublyLinkedLruCache
from fleetpulse.dsa_core.payload_knapsack import PayloadKnapsackOptimizer, PayloadPlan
from fleetpulse.dsa_core.priority_sla_queue import PrioritySlaQueue
from fleetpulse.dsa_core.route_cycle_detector import RouteCycleDetector, RouteNode
from fleetpulse.dsa_core.sliding_window_limiter import SlidingWindowRateLimiter
from fleetpulse.dsa_core.undo_stack import (
    DispatcherUndoStack,
    validate_batch_command_brackets,
)
from fleetpulse.dsa_core.zone_bst import ZoneHierarchyBst

__all__ = [
    "DispatcherUndoStack",
    "DoublyLinkedLruCache",
    "LogStreamMerger",
    "PayloadKnapsackOptimizer",
    "PayloadPlan",
    "PrioritySlaQueue",
    "RouteCycleDetector",
    "RouteNode",
    "SlidingWindowRateLimiter",
    "TelemetryEvent",
    "ZoneHierarchyBst",
    "validate_batch_command_brackets",
]
