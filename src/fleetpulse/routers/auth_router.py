"""Authentication endpoints: login, logout, principal info, and single-use WS tickets."""

from __future__ import annotations

import json
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from fleetpulse.domain.interfaces import AsyncCacheProvider, UserRepository
from fleetpulse.domain.models import AuthenticatedUser
from fleetpulse.routers.dependencies import (
    enforce_api_rate_limit,
    get_auth_service,
    get_bearer_token,
    get_cache,
    get_current_user,
    get_login_rate_limiter,
    get_user_repo,
)
from fleetpulse.routers.errors import problem_responses
from fleetpulse.schemas.auth_schema import (
    LoginRequest,
    TokenResponse,
    UserPrincipalResponse,
    WsTicketResponse,
)
from fleetpulse.services.jwt_auth_service import JwtAuthService, hash_jti
from fleetpulse.services.redis_fixed_window_limiter import FixedWindowRateLimiter

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

WS_TICKET_TTL_SECONDS = 30
WS_TICKET_PREFIX = "ws_ticket:"


@router.post(
    "/token",
    response_model=TokenResponse,
    responses=problem_responses(401, 422, 429, 500),
)
async def issue_token(
    body: LoginRequest,
    request: Request,
    user_repo: Annotated[UserRepository, Depends(get_user_repo)],
    auth_service: Annotated[JwtAuthService, Depends(get_auth_service)],
    login_limiter: Annotated[FixedWindowRateLimiter, Depends(get_login_rate_limiter)],
) -> TokenResponse:
    """Authenticate with email + password and return a signed Bearer JWT."""
    client_ip = request.client.host if request.client is not None else "unknown"
    email_lower = body.username.lower()
    await login_limiter.check(f"login:{client_ip}:{email_lower}")
    user = await auth_service.authenticate(
        email_lower,
        body.password.get_secret_value(),
        user_repo,
    )
    access_token, expires_in = auth_service.create_access_token(user)
    return TokenResponse(access_token=access_token, expires_in=expires_in)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=problem_responses(401, 429, 500),
)
async def logout(
    token: Annotated[str, Depends(get_bearer_token)],
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_service: Annotated[JwtAuthService, Depends(get_auth_service)],
) -> Response:
    """Revoke the caller's token `jti` for its remaining lifetime."""
    _, jti, _, remaining_ttl = auth_service.extract_token_metadata(token)
    await auth_service.revoke_token(jti, remaining_ttl)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=UserPrincipalResponse,
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(401, 429, 500),
)
async def read_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> UserPrincipalResponse:
    """Return the authenticated caller's immutable principal."""
    return UserPrincipalResponse.from_domain(user)


@router.post(
    "/ws-ticket",
    response_model=WsTicketResponse,
    dependencies=[Depends(enforce_api_rate_limit)],
    responses=problem_responses(401, 429, 500),
)
async def issue_ws_ticket(
    token: Annotated[str, Depends(get_bearer_token)],
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    auth_service: Annotated[JwtAuthService, Depends(get_auth_service)],
    cache: Annotated[AsyncCacheProvider, Depends(get_cache)],
) -> WsTicketResponse:
    """Issue a single-use, 30-second WebSocket authentication ticket."""
    principal, jti, iat, _ = auth_service.extract_token_metadata(token)
    exp = auth_service.extract_token_exp(token)
    ticket = secrets.token_urlsafe(32)
    payload = json.dumps(
        {
            "user_id": principal.user_id,
            "jti_hash": hash_jti(jti),
            "role": principal.role.value,
            "zones": sorted(principal.assigned_zones),
            "scopes": sorted(principal.scopes),
            "iat": iat,
            "exp": exp,
        },
        separators=(",", ":"),
    )
    await cache.put(f"{WS_TICKET_PREFIX}{ticket}", payload, ttl_seconds=WS_TICKET_TTL_SECONDS)
    return WsTicketResponse(ticket=ticket, expires_in=WS_TICKET_TTL_SECONDS)


__all__ = ["WS_TICKET_PREFIX", "WS_TICKET_TTL_SECONDS", "router"]
