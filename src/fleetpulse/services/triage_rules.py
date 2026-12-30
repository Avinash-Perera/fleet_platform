"""Polymorphic, deterministic incident-triage rules (Strategy + Chain of Responsibility)."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from pydantic import ValidationError

from fleetpulse.domain.interfaces import AsyncCacheProvider
from fleetpulse.exceptions import FleetPulseError
from fleetpulse.schemas.triage_schema import (
    IncidentSeverity,
    IncidentTriageRequest,
    TriageReportResponse,
)

_LOGGER = logging.getLogger(__name__)

_SEVERITY_RANK: dict[IncidentSeverity, int] = {
    IncidentSeverity.LOW: 0,
    IncidentSeverity.MEDIUM: 1,
    IncidentSeverity.HIGH: 2,
    IncidentSeverity.CRITICAL: 3,
}


def _at_least(baseline: IncidentSeverity, reported: IncidentSeverity | None) -> IncidentSeverity:
    if reported is not None and _SEVERITY_RANK[reported] > _SEVERITY_RANK[baseline]:
        return reported
    return baseline


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in keywords)


@runtime_checkable
class TriageRule(Protocol):
    def matches(self, request: IncidentTriageRequest) -> bool: ...

    def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse: ...


class MonsoonRoadClosureRule:
    _KEYWORDS = ("monsoon", "flood", "landslide", "road closure", "road closed", "road-closure")

    def matches(self, request: IncidentTriageRequest) -> bool:
        return _contains_any(request.description, self._KEYWORDS)

    def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse:
        return TriageReportResponse(
            severity=_at_least(IncidentSeverity.HIGH, request.reported_severity),
            summary="Weather-driven road closure is disrupting last-mile routes.",
            cited_sop_ids=["SOP-SL-MONSOON-01"],
            recommended_actions=[
                "Reroute affected vehicles via the nearest expressway.",
                "Add an SLA buffer to all in-flight parcels in the affected zone.",
                "Notify customers of probable delays.",
            ],
        )


class ExpressSlaSpikeRule:
    _KEYWORDS = ("sla", "breach", "overdue", "express")

    def matches(self, request: IncidentTriageRequest) -> bool:
        return request.reported_severity is IncidentSeverity.CRITICAL or _contains_any(
            request.description, self._KEYWORDS
        )

    def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse:
        return TriageReportResponse(
            severity=_at_least(IncidentSeverity.HIGH, request.reported_severity),
            summary="Express SLA breach risk detected; escalate before deadlines lapse.",
            cited_sop_ids=["SOP-SLA-ESCALATION-02"],
            recommended_actions=[
                "Prioritise express parcels at the head of the dispatch queue.",
                "Escalate to the zone dispatch lead.",
                "Reassign overdue parcels to the nearest available driver.",
            ],
        )


class DepotBacklogRule:
    _KEYWORDS = ("backlog", "congestion", "overflow", "strike")

    def matches(self, request: IncidentTriageRequest) -> bool:
        return _contains_any(request.description, self._KEYWORDS)

    def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse:
        return TriageReportResponse(
            severity=_at_least(IncidentSeverity.MEDIUM, request.reported_severity),
            summary="Depot backlog or congestion is slowing parcel throughput.",
            cited_sop_ids=["SOP-DEPOT-REBALANCE-03"],
            recommended_actions=[
                "Rebalance parcels to neighbouring depots.",
                "Open additional sorting lanes or shifts.",
            ],
        )


class DeterministicFallbackRule:
    """Catch-all safety net so triage never fails and never needs an LLM."""

    def matches(self, request: IncidentTriageRequest) -> bool:
        return True

    def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse:
        return TriageReportResponse(
            severity=request.reported_severity or IncidentSeverity.LOW,
            summary="Incident logged; no specialised rule matched. Manual review required.",
            cited_sop_ids=["SOP-GEN-TRIAGE-00"],
            recommended_actions=["Route to a dispatcher for manual review."],
            used_fallback_rule=True,
        )


def default_rules() -> tuple[TriageRule, ...]:
    """Priority-ordered default chain (fallback last)."""
    return (
        MonsoonRoadClosureRule(),
        ExpressSlaSpikeRule(),
        DepotBacklogRule(),
        DeterministicFallbackRule(),
    )


class TriageRuleEngine:
    """First-match-wins rule chain with fault-tolerant fingerprint-keyed caching."""

    def __init__(
        self,
        rules: Sequence[TriageRule] | None = None,
        cache: AsyncCacheProvider | None = None,
        cache_ttl_seconds: int = 900,
    ) -> None:
        self._rules: tuple[TriageRule, ...] = tuple(rules) if rules else default_rules()
        self._cache = cache
        self._ttl = cache_ttl_seconds

    @staticmethod
    def fingerprint(request: IncidentTriageRequest) -> str:
        severity = request.reported_severity.value if request.reported_severity else ""
        normalized = " ".join(request.description.lower().split())
        raw = "\x1f".join((request.zone_id or "", request.parcel_id or "", normalized, severity))
        return f"triage:fp:{hashlib.sha256(raw.encode()).hexdigest()}"

    async def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse:
        key = self.fingerprint(request)
        if self._cache is not None:
            try:
                cached = await self._cache.get(key)
            except FleetPulseError:
                _LOGGER.warning("Triage cache read failed for key=%s; computing live.", key)
                cached = None
            if cached is not None:
                try:
                    return TriageReportResponse.model_validate_json(cached)
                except ValidationError:
                    pass  # corrupt entry: recompute and overwrite

        for rule in self._rules:
            if rule.matches(request):
                report = rule.evaluate(request)
                break
        else:
            report = DeterministicFallbackRule().evaluate(request)

        if self._cache is not None:
            try:
                await self._cache.put(key, report.model_dump_json(), self._ttl)
            except FleetPulseError:
                _LOGGER.warning("Triage cache write failed for key=%s; returning report.", key)
        return report


__all__ = [
    "DepotBacklogRule",
    "DeterministicFallbackRule",
    "ExpressSlaSpikeRule",
    "MonsoonRoadClosureRule",
    "TriageRule",
    "TriageRuleEngine",
    "default_rules",
]
