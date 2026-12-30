"""Dispatch orchestration: policy -> repository -> post-commit cache & broadcast."""

from __future__ import annotations

import logging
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
    ParcelPage,
    ParcelRecord,
    UserRole,
    ZonePendingSummary,
)
from fleetpulse.exceptions import AuthorizationError, NotFoundError
from fleetpulse.schemas.dispatch_schema import (
    ClaimParcelRequest,
    CreateParcelRequest,
    DispatchWsEvent,
    ParcelResponse,
)
from fleetpulse.services.auth_policy import AuthorizationPolicy
from fleetpulse.services.post_commit import PostCommitActions

_LOGGER = logging.getLogger(__name__)
_NOT_FOUND_MESSAGE = "Parcel not found."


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
        parcel_cache_ttl_seconds: int = 60,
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

    async def create_parcel(
        self,
        actor: AuthenticatedUser,
        request: CreateParcelRequest,
        post_commit: PostCommitActions,
    ) -> ParcelRecord:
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
        record = ParcelRecord(parcel=created, status="PENDING", assigned_driver_id=None)
        payload_json = ParcelResponse.from_record(record).model_dump_json()
        event = DispatchWsEvent(
            event_type="PARCEL_CREATED",
            zone_id=created.zone_id,
            parcel_id=created.parcel_id,
            occurred_at=self._clock(),
        )
        cache_key = _parcel_key(created.parcel_id)

        async def _cache_created() -> None:
            await self._cache.put(cache_key, payload_json, self._ttl)

        async def _publish_created() -> None:
            await self._publish(event)

        post_commit.add(_cache_created)
        post_commit.add(_publish_created)
        return record

    async def _load_cached(self, parcel_id: str) -> ParcelRecord | None:
        raw = await self._cache.get(_parcel_key(parcel_id))
        if raw is None:
            return None
        try:
            data = ParcelResponse.model_validate_json(raw)
        except ValidationError:
            return None  # poisoned/corrupt entry: fall back to the source of truth
        return data.to_record()

    async def get_parcel(self, actor: AuthenticatedUser, parcel_id: str) -> ParcelRecord:
        cached = await self._load_cached(parcel_id)
        from_cache = cached is not None
        record = cached if cached is not None else await self._repo.get_parcel_record(parcel_id)
        if record is None:
            raise NotFoundError(_NOT_FOUND_MESSAGE)

        # ABAC must run on EVERY path (including cache hits), and unauthorized reads are
        # disguised as 404 NotFoundError to prevent cross-zone ID enumeration.
        try:
            self._policy.authorize_parcel_read(actor, record.parcel.zone_id)
        except AuthorizationError as exc:
            _LOGGER.warning(
                "Hidden unauthorized parcel read: user_id=%s parcel_id=%s zone_id=%s",
                actor.user_id,
                parcel_id,
                record.parcel.zone_id,
            )
            raise NotFoundError(_NOT_FOUND_MESSAGE) from exc

        if not from_cache:
            await self._cache.put(
                _parcel_key(parcel_id),
                ParcelResponse.from_record(record).model_dump_json(),
                self._ttl,
            )
        return record

    async def get_parcel_details(self, actor: AuthenticatedUser, parcel_id: str) -> ParcelDetails:
        details = await self._repo.get_parcel_with_details(parcel_id)
        if details is None:
            raise NotFoundError(_NOT_FOUND_MESSAGE)
        try:
            self._policy.authorize_parcel_read(actor, details.parcel.zone_id)
        except AuthorizationError as exc:
            _LOGGER.warning(
                "Hidden unauthorized parcel details read: user_id=%s parcel_id=%s zone_id=%s",
                actor.user_id,
                parcel_id,
                details.parcel.zone_id,
            )
            raise NotFoundError(_NOT_FOUND_MESSAGE) from exc
        return details

    async def list_pending_page(
        self,
        actor: AuthenticatedUser,
        zone_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> ParcelPage:
        self._policy.authorize_parcel_read(actor, zone_id)
        return await self._repo.list_pending_parcels_page(zone_id, limit=limit, cursor=cursor)

    async def claim_next_parcel(
        self,
        actor: AuthenticatedUser,
        zone_id: str,
        request: ClaimParcelRequest,
        post_commit: PostCommitActions,
    ) -> ParcelRecord | None:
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
        record = ParcelRecord(
            parcel=claimed,
            status="ASSIGNED",
            assigned_driver_id=request.driver_id,
        )
        cache_key = _parcel_key(claimed.parcel_id)
        event = DispatchWsEvent(
            event_type="PARCEL_ASSIGNED",
            zone_id=zone_id,
            parcel_id=claimed.parcel_id,
            driver_id=request.driver_id,
            occurred_at=now,
        )

        async def _invalidate_claimed() -> None:
            await self._cache.delete(cache_key)

        async def _publish_claimed() -> None:
            await self._publish(event)

        post_commit.add(_invalidate_claimed)
        post_commit.add(_publish_claimed)
        return record

    async def list_zones_with_pending(
        self, actor: AuthenticatedUser, limit_per_zone: int = 50
    ) -> list[ZonePendingSummary]:
        self._policy.require_roles(actor, (UserRole.ADMIN, UserRole.ANALYST, UserRole.DISPATCHER))
        zone_ids = (
            None if actor.role in (UserRole.ADMIN, UserRole.ANALYST) else actor.assigned_zones
        )
        summaries = await self._repo.list_zones_with_pending_parcels(
            limit_per_zone=limit_per_zone,
            zone_ids=zone_ids,
        )
        return list(summaries)


__all__ = ["DispatchService"]
