"""Adversarial red-team pytest suite for `RouteNode` and `RouteCycleDetector`.

Covers empty chains, single-node acyclic and self-loop cases, 2-node loops,
mid-chain cycle entry detection, `CycleDetectedError` diagnostics, value-equal
distinct nodes, and 10,000-node scale chains without recursion overflow.
"""

from __future__ import annotations

import pytest

from fleetpulse.domain.models.route_stop import RouteStop
from fleetpulse.dsa_core.route_cycle_detector import RouteCycleDetector, RouteNode
from fleetpulse.exceptions import CycleDetectedError


def _make_stop(index: int, stop_id: str | None = None) -> RouteStop:
    return RouteStop(
        stop_id=stop_id or f"STOP-{index:05d}",
        zone_id="LK-CMB-01",
        latitude=6.9271 + (index % 100) * 0.0001,
        longitude=79.8612 + (index % 100) * 0.0001,
        sequence_index=index,
    )


def _build_chain(length: int) -> list[RouteNode]:
    nodes = [RouteNode(stop=_make_stop(i)) for i in range(length)]
    for i in range(length - 1):
        nodes[i].next = nodes[i + 1]
    return nodes


class TestRouteCycleDetector:
    """Red-team tests for `RouteCycleDetector`."""

    def test_empty_route_is_acyclic(self) -> None:
        assert RouteCycleDetector.has_cycle(None) is False
        assert RouteCycleDetector.find_cycle_entry(None) is None
        RouteCycleDetector.validate_acyclic(None)

    def test_single_node_acyclic(self) -> None:
        node = RouteNode(stop=_make_stop(0))
        assert RouteCycleDetector.has_cycle(node) is False
        assert RouteCycleDetector.find_cycle_entry(node) is None
        RouteCycleDetector.validate_acyclic(node)

    def test_single_node_self_loop(self) -> None:
        node = RouteNode(stop=_make_stop(0, stop_id="STOP-SELF"))
        node.next = node

        assert RouteCycleDetector.has_cycle(node) is True
        assert RouteCycleDetector.find_cycle_entry(node) is node
        with pytest.raises(CycleDetectedError, match="STOP-SELF"):
            RouteCycleDetector.validate_acyclic(node)

    def test_two_node_loop_entry_at_head_and_second(self) -> None:
        n0 = RouteNode(_make_stop(0, stop_id="STOP-A"))
        n1 = RouteNode(_make_stop(1, stop_id="STOP-B"))
        n0.next = n1
        n1.next = n0

        assert RouteCycleDetector.has_cycle(n0) is True
        assert RouteCycleDetector.find_cycle_entry(n0) is n0
        with pytest.raises(CycleDetectedError, match="STOP-A"):
            RouteCycleDetector.validate_acyclic(n0)

        # Now point n1 back to itself
        n1.next = n1
        assert RouteCycleDetector.has_cycle(n0) is True
        assert RouteCycleDetector.find_cycle_entry(n0) is n1
        with pytest.raises(CycleDetectedError, match="STOP-B"):
            RouteCycleDetector.validate_acyclic(n0)

    def test_mid_chain_loop_entry_verification(self) -> None:
        nodes = _build_chain(8)
        # 0 -> 1 -> 2 -> 3 -> 4 -> 5 -> 6 -> 7 -> 3
        nodes[7].next = nodes[3]

        detector = RouteCycleDetector()
        assert detector.has_cycle(nodes[0]) is True
        entry = detector.find_cycle_entry(nodes[0])
        assert entry is nodes[3]
        assert entry.stop.stop_id == "STOP-00003"

        with pytest.raises(CycleDetectedError, match="STOP-00003"):
            detector.validate_acyclic(nodes[0])

    def test_value_equal_distinct_stops_do_not_trigger_false_cycle(self) -> None:
        """Two distinct `RouteNode` instances wrapping equal `RouteStop` values are acyclic."""
        duplicate_stop = _make_stop(42, stop_id="STOP-DUP")
        n0 = RouteNode(stop=duplicate_stop)
        n1 = RouteNode(stop=duplicate_stop)
        n0.next = n1

        assert RouteCycleDetector.has_cycle(n0) is False
        assert RouteCycleDetector.find_cycle_entry(n0) is None
        RouteCycleDetector.validate_acyclic(n0)

    def test_10000_node_acyclic_chain_no_recursion_limit(self) -> None:
        nodes = _build_chain(10_000)
        head = nodes[0]

        assert RouteCycleDetector.has_cycle(head) is False
        assert RouteCycleDetector.find_cycle_entry(head) is None
        RouteCycleDetector.validate_acyclic(head)

    def test_10000_node_chain_with_tail_cycle(self) -> None:
        nodes = _build_chain(10_000)
        nodes[-1].next = nodes[7_500]

        assert RouteCycleDetector.has_cycle(nodes[0]) is True
        assert RouteCycleDetector.find_cycle_entry(nodes[0]) is nodes[7_500]
        with pytest.raises(CycleDetectedError, match="STOP-07500"):
            RouteCycleDetector.validate_acyclic(nodes[0])
