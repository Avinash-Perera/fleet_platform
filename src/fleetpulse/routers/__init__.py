"""FastAPI HTTP & WebSocket presentation layer — Steps 1B.4 & 1B.5."""

from __future__ import annotations

from fleetpulse.routers.auth_router import router as auth_router
from fleetpulse.routers.body_limit_middleware import BodySizeLimitMiddleware
from fleetpulse.routers.dispatch_router import router as dispatch_router
from fleetpulse.routers.errors import (
    PROBLEM_MEDIA_TYPE,
    problem_response,
    problem_responses,
    register_error_handlers,
)
from fleetpulse.routers.health_router import router as health_router
from fleetpulse.routers.logging_middleware import (
    AccessLogMiddleware,
    JsonLogFormatter,
    redact_sensitive_text,
)
from fleetpulse.routers.optimize_router import router as optimize_router
from fleetpulse.routers.parcel_router import router as parcel_router
from fleetpulse.routers.trace_context import (
    TRACE_ID_HEADER,
    TraceContextMiddleware,
    get_trace_id,
    get_user_id,
    reset_user_id,
    resolve_trace_id,
    set_user_id,
)
from fleetpulse.routers.triage_router import router as triage_router
from fleetpulse.routers.ws_router import router as ws_router

__all__ = [
    "AccessLogMiddleware",
    "BodySizeLimitMiddleware",
    "JsonLogFormatter",
    "PROBLEM_MEDIA_TYPE",
    "TRACE_ID_HEADER",
    "TraceContextMiddleware",
    "auth_router",
    "dispatch_router",
    "get_trace_id",
    "get_user_id",
    "health_router",
    "optimize_router",
    "parcel_router",
    "problem_response",
    "problem_responses",
    "redact_sensitive_text",
    "register_error_handlers",
    "reset_user_id",
    "resolve_trace_id",
    "set_user_id",
    "triage_router",
    "ws_router",
]
