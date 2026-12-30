"""FastAPI HTTP & WebSocket presentation layer — Step 1B.4."""

from __future__ import annotations

from fleetpulse.routers.auth_router import router as auth_router
from fleetpulse.routers.dispatch_router import router as dispatch_router
from fleetpulse.routers.errors import (
    PROBLEM_MEDIA_TYPE,
    problem_response,
    problem_responses,
    register_error_handlers,
)
from fleetpulse.routers.optimize_router import router as optimize_router
from fleetpulse.routers.parcel_router import router as parcel_router
from fleetpulse.routers.trace_context import (
    TRACE_ID_HEADER,
    TraceContextMiddleware,
    get_trace_id,
    resolve_trace_id,
)
from fleetpulse.routers.triage_router import router as triage_router
from fleetpulse.routers.ws_router import router as ws_router

__all__ = [
    "PROBLEM_MEDIA_TYPE",
    "TRACE_ID_HEADER",
    "TraceContextMiddleware",
    "auth_router",
    "dispatch_router",
    "get_trace_id",
    "optimize_router",
    "parcel_router",
    "problem_response",
    "problem_responses",
    "register_error_handlers",
    "resolve_trace_id",
    "triage_router",
    "ws_router",
]
