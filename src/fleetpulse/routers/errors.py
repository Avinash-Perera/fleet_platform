"""RFC 7807 `application/problem+json` exception handlers and OpenAPI error specs."""

from __future__ import annotations

import logging
import math
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from fleetpulse.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    DuplicateEmailError,
    FleetPulseError,
    NotFoundError,
    OptimizationTimeoutError,
    RateLimitExceededError,
    RepositoryError,
)
from fleetpulse.routers.trace_context import TRACE_ID_HEADER, get_trace_id
from fleetpulse.schemas.problem_schema import ProblemDetails
from fleetpulse.services.cursor_codec import InvalidCursorError
from fleetpulse.services.idempotency_service import InvalidIdempotencyKeyError
from fleetpulse.services.optimization_service import OptimizationLimitError

_LOGGER = logging.getLogger(__name__)
PROBLEM_MEDIA_TYPE = "application/problem+json"


def problem_response(
    *,
    request: Request,
    status: int,
    title: str,
    detail: str,
    error_type: str = "about:blank",
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build an RFC 7807 `application/problem+json` JSONResponse carrying `trace_id`."""
    trace_id = get_trace_id(request)
    body = ProblemDetails(
        type=error_type,
        title=title,
        status=status,
        detail=detail,
        trace_id=trace_id,
    )
    response_headers = {TRACE_ID_HEADER: trace_id}
    if headers:
        response_headers.update(headers)
    return JSONResponse(
        status_code=status,
        content=body.model_dump(mode="json"),
        media_type=PROBLEM_MEDIA_TYPE,
        headers=response_headers,
    )


def problem_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses=` metadata declaring `application/problem+json` error schemas."""
    descriptions: dict[int, str] = {
        400: "Bad Request",
        401: "Unauthorized",
        403: "Forbidden",
        404: "Not Found",
        409: "Conflict",
        413: "Payload Too Large",
        422: "Unprocessable Entity",
        429: "Too Many Requests",
        500: "Internal Server Error",
        503: "Service Unavailable",
        504: "Gateway Timeout",
    }
    return {
        code: {
            "description": descriptions.get(code, "Error"),
            "model": ProblemDetails,
            "content": {PROBLEM_MEDIA_TYPE: {}},
        }
        for code in status_codes
    }


def register_error_handlers(app: FastAPI) -> None:
    """Attach all domain, validation, HTTP, and catch-all RFC 7807 handlers."""

    @app.exception_handler(AuthenticationError)
    async def handle_authentication(request: Request, exc: AuthenticationError) -> JSONResponse:
        return problem_response(
            request=request,
            status=401,
            title="Unauthorized",
            detail=str(exc) or "Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(AuthorizationError)
    async def handle_authorization(request: Request, exc: AuthorizationError) -> JSONResponse:
        return problem_response(
            request=request,
            status=403,
            title="Forbidden",
            detail=str(exc) or "Access denied.",
        )

    @app.exception_handler(NotFoundError)
    async def handle_not_found(request: Request, exc: NotFoundError) -> JSONResponse:
        return problem_response(
            request=request,
            status=404,
            title="Not Found",
            detail=str(exc) or "Resource not found.",
        )

    @app.exception_handler(DuplicateEmailError)
    @app.exception_handler(ConflictError)
    async def handle_conflict(request: Request, exc: ConflictError) -> JSONResponse:
        return problem_response(
            request=request,
            status=409,
            title="Conflict",
            detail=str(exc) or "Resource conflict.",
        )

    @app.exception_handler(InvalidCursorError)
    @app.exception_handler(InvalidIdempotencyKeyError)
    async def handle_bad_request_value(
        request: Request, exc: InvalidCursorError | InvalidIdempotencyKeyError
    ) -> JSONResponse:
        return problem_response(
            request=request,
            status=400,
            title="Bad Request",
            detail=str(exc) or "Invalid request parameter.",
        )

    @app.exception_handler(OptimizationLimitError)
    async def handle_optimization_limit(
        request: Request, exc: OptimizationLimitError
    ) -> JSONResponse:
        return problem_response(
            request=request,
            status=422,
            title="Unprocessable Entity",
            detail=str(exc) or "Optimization limit exceeded.",
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return problem_response(
            request=request,
            status=422,
            title="Unprocessable Entity",
            detail="Request validation failed.",
        )

    @app.exception_handler(RateLimitExceededError)
    async def handle_rate_limit(request: Request, exc: RateLimitExceededError) -> JSONResponse:
        retry_after = (
            max(1, math.ceil(exc.retry_after_seconds))
            if exc.retry_after_seconds is not None
            else 60
        )
        return problem_response(
            request=request,
            status=429,
            title="Too Many Requests",
            detail=str(exc) or "Rate limit exceeded.",
            headers={"Retry-After": str(retry_after)},
        )

    @app.exception_handler(OptimizationTimeoutError)
    async def handle_optimization_timeout(
        request: Request, exc: OptimizationTimeoutError
    ) -> JSONResponse:
        return problem_response(
            request=request,
            status=504,
            title="Gateway Timeout",
            detail=str(exc) or "Payload optimization timed out.",
        )

    @app.exception_handler(RepositoryError)
    async def handle_repository_error(request: Request, exc: RepositoryError) -> JSONResponse:
        trace_id = get_trace_id(request)
        _LOGGER.exception("Repository error [trace_id=%s]: %s", trace_id, exc)
        return problem_response(
            request=request,
            status=500,
            title="Internal Server Error",
            detail="An unexpected internal error occurred.",
        )

    @app.exception_handler(FleetPulseError)
    async def handle_fleetpulse_error(request: Request, exc: FleetPulseError) -> JSONResponse:
        return problem_response(
            request=request,
            status=400,
            title="Bad Request",
            detail=str(exc) or "Request could not be processed.",
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = str(exc.detail) if exc.detail else "HTTP error."
        headers = dict(exc.headers) if exc.headers else None
        return problem_response(
            request=request,
            status=exc.status_code,
            title=detail if exc.status_code < 500 else "Internal Server Error",
            detail=detail,
            headers=headers,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        trace_id = get_trace_id(request)
        _LOGGER.exception("Unhandled exception [trace_id=%s]: %s", trace_id, exc)
        return problem_response(
            request=request,
            status=500,
            title="Internal Server Error",
            detail="An unexpected internal error occurred.",
        )


__all__ = ["PROBLEM_MEDIA_TYPE", "problem_response", "problem_responses", "register_error_handlers"]
