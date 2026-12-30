"""Tests for the polymorphic triage rule engine and fingerprint cache."""

from __future__ import annotations

import pytest

from fleetpulse.domain.interfaces import AsyncCacheProvider
from fleetpulse.repositories import InMemoryAsyncCacheAdapter
from fleetpulse.schemas.triage_schema import (
    IncidentSeverity,
    IncidentTriageRequest,
    TriageReportResponse,
)
from fleetpulse.services import (
    DepotBacklogRule,
    DeterministicFallbackRule,
    ExpressSlaSpikeRule,
    MonsoonRoadClosureRule,
    TriageRule,
    TriageRuleEngine,
)


def _req(text: str, **kw: object) -> IncidentTriageRequest:
    return IncidentTriageRequest.model_validate({"description": text, **kw})


@pytest.mark.parametrize(
    ("rule", "text", "sop"),
    [
        (MonsoonRoadClosureRule(), "Landslide blocked A1 near Kadugannawa", "SOP-SL-MONSOON-01"),
        (ExpressSlaSpikeRule(), "Express parcels overdue", "SOP-SLA-ESCALATION-02"),
        (DepotBacklogRule(), "Depot congestion at Peliyagoda", "SOP-DEPOT-REBALANCE-03"),
    ],
)
def test_rule_matches_and_cites_sop(rule: TriageRule, text: str, sop: str) -> None:
    assert isinstance(rule, TriageRule)
    request = _req(text)
    assert rule.matches(request)
    report = rule.evaluate(request)
    assert sop in report.cited_sop_ids
    assert not report.used_fallback_rule


def test_monsoon_severity_and_actions() -> None:
    rule = MonsoonRoadClosureRule()
    assert rule.evaluate(_req("flood")).severity is IncidentSeverity.HIGH
    critical = rule.evaluate(_req("flood", reported_severity="critical"))
    assert critical.severity is IncidentSeverity.CRITICAL
    assert any("expressway" in a for a in critical.recommended_actions)
    assert any("SLA buffer" in a for a in critical.recommended_actions)


def test_sla_rule_matches_on_critical_severity_alone() -> None:
    assert ExpressSlaSpikeRule().matches(_req("something odd", reported_severity="critical"))
    assert not ExpressSlaSpikeRule().matches(_req("something odd", reported_severity="low"))


async def test_unknown_text_hits_fallback() -> None:
    report = await TriageRuleEngine().evaluate(_req("A cat sat on the van"))
    assert report.used_fallback_rule
    assert report.cited_sop_ids == ["SOP-GEN-TRIAGE-00"]
    assert DeterministicFallbackRule().matches(_req("x"))


async def test_priority_order_monsoon_beats_backlog() -> None:
    report = await TriageRuleEngine().evaluate(_req("Flood causing depot backlog"))
    assert report.cited_sop_ids == ["SOP-SL-MONSOON-01"]


async def test_engine_without_matching_rules_still_falls_back() -> None:
    report = await TriageRuleEngine(rules=[DepotBacklogRule()]).evaluate(_req("nothing"))
    assert report.used_fallback_rule


class _CountingRule:
    def __init__(self) -> None:
        self.calls = 0

    def matches(self, request: IncidentTriageRequest) -> bool:
        return True

    def evaluate(self, request: IncidentTriageRequest) -> TriageReportResponse:
        self.calls += 1
        return DeterministicFallbackRule().evaluate(request)


async def test_second_identical_incident_hits_cache() -> None:
    cache = InMemoryAsyncCacheAdapter()
    rule = _CountingRule()
    engine = TriageRuleEngine(rules=[rule], cache=cache)
    first = await engine.evaluate(_req("Same  incident", zone_id="CMB-01"))
    second = await engine.evaluate(_req("  same INCIDENT ", zone_id="CMB-01"))  # normalized
    assert first == second
    assert rule.calls == 1
    await engine.evaluate(_req("same incident", zone_id="KDY-01"))  # different zone
    assert rule.calls == 2


async def test_corrupt_cache_entry_recomputed() -> None:
    cache: AsyncCacheProvider = InMemoryAsyncCacheAdapter()
    request = _req("flood")
    await cache.put(TriageRuleEngine.fingerprint(request), "{not json")
    report = await TriageRuleEngine(cache=cache).evaluate(request)
    assert "SOP-SL-MONSOON-01" in report.cited_sop_ids


def test_fingerprint_is_deterministic_and_severity_sensitive() -> None:
    a = TriageRuleEngine.fingerprint(_req("x"))
    assert a.startswith("triage:fp:")
    assert len(a) == len("triage:fp:") + 64
    assert a == TriageRuleEngine.fingerprint(_req("X "))
    assert a != TriageRuleEngine.fingerprint(_req("x", reported_severity="high"))
    assert a != TriageRuleEngine.fingerprint(_req("x", parcel_id="P-1"))


def test_rules_do_not_downgrade_reported_severity() -> None:
    sla = ExpressSlaSpikeRule().evaluate(_req("odd", reported_severity="critical"))
    assert sla.severity is IncidentSeverity.CRITICAL
    backlog = DepotBacklogRule().evaluate(_req("depot backlog", reported_severity="high"))
    assert backlog.severity is IncidentSeverity.HIGH


async def test_cache_outage_falls_back_to_live_evaluation() -> None:
    from fleetpulse.exceptions import RepositoryError

    class BrokenCache:
        async def get(self, key: str) -> str | None:
            raise RepositoryError("Redis down")

        async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
            raise RepositoryError("Redis down")

        async def put_if_absent(self, key: str, value: str, ttl_seconds: int | None = None) -> bool:
            raise RepositoryError("Redis down")

        async def delete(self, key: str) -> bool:
            raise RepositoryError("Redis down")

        async def pop(self, key: str) -> str | None:
            raise RepositoryError("Redis down")

        async def incr(self, key: str, ttl_seconds: int | None = None) -> int:
            raise RepositoryError("Redis down")

    report = await TriageRuleEngine(cache=BrokenCache()).evaluate(_req("flood on A1"))
    assert "SOP-SL-MONSOON-01" in report.cited_sop_ids
