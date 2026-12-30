"""Authentication API contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, SecretStr

from fleetpulse.domain.models.auth_user import AuthenticatedUser, UserRole
from fleetpulse.schemas._common import REQUEST_CONFIG, RESPONSE_CONFIG, NonBlankStr


class LoginRequest(BaseModel):
    model_config = REQUEST_CONFIG

    username: NonBlankStr
    password: SecretStr = Field(min_length=1, max_length=1024)


class TokenResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    access_token: str = Field(min_length=1, max_length=4096)
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(gt=0)


class WsTicketResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    ticket: NonBlankStr
    expires_in: int = Field(gt=0)


class UserPrincipalResponse(BaseModel):
    model_config = RESPONSE_CONFIG

    user_id: NonBlankStr
    role: UserRole
    assigned_zones: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)

    @classmethod
    def from_domain(cls, user: AuthenticatedUser) -> UserPrincipalResponse:
        return cls(
            user_id=user.user_id,
            role=user.role,
            assigned_zones=sorted(user.assigned_zones),
            scopes=sorted(user.scopes),
        )


__all__ = ["LoginRequest", "TokenResponse", "UserPrincipalResponse", "WsTicketResponse"]
