"""Custom domain and algorithmic exception hierarchy for FleetPulse."""

from __future__ import annotations


class FleetPulseError(Exception):
    """Base exception for all FleetPulse domain and algorithmic errors."""


class RateLimitExceededError(FleetPulseError):
    """Raised when a caller exceeds the configured request rate limit."""

    def __init__(
        self,
        message: str = "Rate limit exceeded.",
        *,
        client_id: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.client_id = client_id
        self.retry_after_seconds = retry_after_seconds


class EmptyStructureError(FleetPulseError):
    """Raised when popping, dequeuing, or peeking an empty data structure."""


class InvalidCommandError(FleetPulseError):
    """Raised when a dispatch command or command expression violates invariants."""


class CycleDetectedError(FleetPulseError):
    """Raised when a circular route or cyclic zone dependency is detected."""


class RecursionDepthExceededError(FleetPulseError):
    """Raised when recursive traversal exceeds the configured MAX_DEPTH guard."""


class AuthenticationError(FleetPulseError):
    """Raised when credentials or an access token are missing, invalid, or expired."""


class AuthorizationError(FleetPulseError):
    """Raised when an authenticated principal lacks permission for an action."""


class NotFoundError(FleetPulseError):
    """Raised when a requested resource does not exist (or is hidden for ABAC)."""


class ConflictError(FleetPulseError):
    """Raised when a write violates uniqueness or state invariants."""


class DuplicateEmailError(ConflictError):
    """Raised when creating a user whose email is already registered."""

    def __init__(self, email: str) -> None:
        super().__init__(f"Email already registered: {email}")
        self.email = email


class RepositoryError(FleetPulseError):
    """Raised when an underlying storage/cache/broker operation fails unexpectedly."""


class OptimizationTimeoutError(FleetPulseError, TimeoutError):
    """Raised when payload optimization exceeds the configured execution timeout."""


__all__ = [
    "AuthenticationError",
    "AuthorizationError",
    "ConflictError",
    "CycleDetectedError",
    "DuplicateEmailError",
    "EmptyStructureError",
    "FleetPulseError",
    "InvalidCommandError",
    "NotFoundError",
    "OptimizationTimeoutError",
    "RateLimitExceededError",
    "RecursionDepthExceededError",
    "RepositoryError",
]
