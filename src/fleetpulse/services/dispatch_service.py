"""Dispatch orchestration: policy -> repository -> cache -> broadcast."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import ValidationError

from fleetpulse.domain.interfaces import AsyncCacheProvider, DispatchRepository, EventBroadcaster
from fleetpulse.domain.models import (
    AuthenticatedUser,
    DispatchCommand,
    Parcel,
    ParcelDetails,
    UserRole,
    ZonePendingSummary,
)
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    CreateParcelRequest,
    DispatchWsEvent,
    ParcelResponse,
)
from fleetpulse.services.auth_policy import AuthorizationPolicy


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parcel_key(parcel_id: str) -> str:
    return f"parcel:{parcel_id}"


class DispatchService:
    """Coordinates parcel creation, cached reads, concurrent-safe claims and zone views."""

    def __init__(
        self,
        repo: DispatchRepository,
        cache: AsyncCacheProvider,
        broadcaster: EventBroadcaster,
        policy: AuthorizationPolicy,
        parcel_cache_ttl_seconds: int = 300,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repo = repo
        self._cache = cache
        self._broadcaster = broadcaster
        self._policy = policy
        self._ttl = parcel_cache_ttl_seconds
        self._clock = clock or _utc_now

    async def _publish(self, event: DispatchWsEvent) -> None:
        await self._broadcaster.publish(f"zone:{event.zone_id}", event.model_dump_json())

    async def create_parcel(self, actor: AuthenticatedUser, request: CreateParcelRequest) -> Parcel:
        self._policy.authorize_parcel_create(actor, request.zone_id)
        parcel = Parcel(
            parcel_id=request.parcel_id,
            zone_id=request.zone_id,
            weight_kg=request.weight_kg,
            delivery_fee=request.delivery_fee,
            sla_deadline=request.sla_deadline,
            priority=request.priority,
            currency=request.currency,
        )
        created = await self._repo.create_parcel(parcel)
        await self._cache.put(
            _parcel_key(created.parcel_id),
            ParcelResponse.from_domain(created).model_dump_json(),
            self._ttl,
        )
        await self._publish(
            DispatchWsEvent(
                event_type="PARCEL_CREATED",
                zone_id=created.zone_id,
                parcel_id=created.parcel_id,
                occurred_at=self._clock(),
            )
        )
        return created

    async def _load_cached(self, parcel_id: str) -> Parcel | None:
        raw = await self._cache.get(_parcel_key(parcel_id))
        if raw is None:
            return None
        try:
            data = ParcelResponse.model_validate_json(raw)
        except ValidationError:
            return None  # poisoned/corrupt entry: fall back to the source of truth
        return Parcel(
            parcel_id=data.parcel_id,
            zone_id=data.zone_id,
            weight_kg=data.weight_kg,
            delivery_fee=data.delivery_fee,
            sla_deadline=data.sla_deadline,
            priority=data.priority,
            currency=data.currency,
        )

    async def get_parcel(self, actor: AuthenticatedUser, parcel_id: str) -> Parcel | None:
        parcel = await self._load_cached(parcel_id)
        if parcel is None:
            parcel = await self._repo.get_parcel(parcel_id)
            if parcel is None:
                return None
            await self._cache.put(
                _parcel_key(parcel_id),
                ParcelResponse.from_domain(parcel).model_dump_json(),
                self._ttl,
            )
        # ABAC must run on EVERY path, including cache hits.
        self._policy.authorize_parcel_read(actor, parcel.zone_id)
        return parcel

    async def get_parcel_details(
        self, actor: AuthenticatedUser, parcel_id: str
    ) -> ParcelDetails | None:
        details = await self._repo.get_parcel_with_details(parcel_id)
        if details is None:
            return None
        self._policy.authorize_parcel_read(actor, details.parcel.zone_id)
        return details

    async def claim_next_parcel(
        self, actor: AuthenticatedUser, zone_id: str, request: ClaimParcelRequest
    ) -> Parcel | None:
        self._policy.authorize_dispatch_claim(actor, zone_id)
        claimed = await self._repo.claim_next_parcel_for_zone(zone_id, request.driver_id)
        if claimed is None:
            return None
        now = self._clock()
        await self._repo.record_dispatch_command(
            DispatchCommand(
                command_id=f"CMD-{uuid.uuid4().hex[:12]}",
                action="ASSIGN",
                parcel_id=claimed.parcel_id,
                driver_id=request.driver_id,
                issued_at=now,
                reason=f"claimed_by:{actor.user_id}",
            )
        )
        await self._cache.delete(_parcel_key(claimed.parcel_id))
        await self._publish(
            DispatchWsEvent(
                event_type="PARCEL_ASSIGNED",
                zone_id=zone_id,
                parcel_id=claimed.parcel_id,
                driver_id=request.driver_id,
                occurred_at=now,
            )
        )
        return claimed

    async def list_zones_with_pending(
        self, actor: AuthenticatedUser, limit_per_zone: int = 50
    ) -> list[ZonePendingSummary]:
        self._policy.require_roles(actor, (UserRole.ADMIN, UserRole.ANALYST, UserRole.DISPATCHER))
        summaries = await self._repo.list_zones_with_pending_parcels(limit_per_zone)
        if actor.role in (UserRole.ADMIN, UserRole.ANALYST):
            return list(summaries)
        return [s for s in summaries if s.zone.zone_id in actor.assigned_zones]


__all__ = ["DispatchService"]
