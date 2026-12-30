"""Business services — depend only on `domain` interfaces/models and `schemas` DTOs."""

from __future__ import annotations

from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.cursor_codec import (
    CURSOR_VERSION,
    InvalidCursorError,
    ParcelCursor,
    decode_cursor,
    encode_cursor,
)
from fleetpulse.services.dispatch_service import DispatchService
from fleetpulse.services.idempotency_service import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    IdempotencyDecision,
    IdempotencyService,
    InvalidIdempotencyKeyError,
    hash_request_payload,
    validate_idempotency_key,
)
from fleetpulse.services.jwt_auth_service import JwtAuthService, hash_jti
from fleetpulse.services.optimization_service import OptimizationLimitError, OptimizationService
from fleetpulse.services.post_commit import PostCommitAction, PostCommitActions
from fleetpulse.services.redis_fixed_window_limiter import FixedWindowRateLimiter
from fleetpulse.services.triage_rules import (
    DepotBacklogRule,
    DeterministicFallbackRule,
    ExpressSlaSpikeRule,
    MonsoonRoadClosureRule,
    TriageRule,
    TriageRuleEngine,
)

__all__ = [
    "AuthorizationPolicy",
    "CURSOR_VERSION",
    "DepotBacklogRule",
    "DeterministicFallbackRule",
    "DispatchService",
    "ExpressSlaSpikeRule",
    "FixedWindowRateLimiter",
    "IDEMPOTENCY_HEADER",
    "IDEMPOTENT_REPLAYED_HEADER",
    "IdempotencyDecision",
    "IdempotencyService",
    "InvalidCursorError",
    "InvalidIdempotencyKeyError",
    "JwtAuthService",
    "MonsoonRoadClosureRule",
    "OptimizationLimitError",
    "OptimizationService",
    "ParcelCursor",
    "PostCommitAction",
    "PostCommitActions",
    "TriageRule",
    "TriageRuleEngine",
    "decode_cursor",
    "encode_cursor",
    "hash_jti",
    "hash_request_payload",
    "validate_idempotency_key",
]
