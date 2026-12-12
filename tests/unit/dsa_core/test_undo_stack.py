"""Adversarial red-team pytest suite for `DispatcherUndoStack` and bracket validation.

Covers empty structures, LIFO invariants, max-depth bounds, GC reference-severing,
`tracemalloc` memory-leak checks over 10k cycles, and malformed command bracket expressions.
"""

from __future__ import annotations

import gc
import tracemalloc
import weakref
from datetime import UTC, datetime

import pytest

from fleetpulse.domain.models.dispatch_command import DispatchCommand
from fleetpulse.dsa_core.undo_stack import (
    DispatcherUndoStack,
    validate_batch_command_brackets,
)
from fleetpulse.exceptions import EmptyStructureError, InvalidCommandError


class _TrackedPayload:
    """Heap-allocated payload supporting weak references for GC leak checks."""

    def __init__(self, label: str) -> None:
        self.label = label


def _make_command(index: int) -> DispatchCommand:
    return DispatchCommand(
        command_id=f"CMD-{index:05d}",
        action="ASSIGN",
        parcel_id=f"PCL-{index:05d}",
        driver_id=f"DRV-{index % 10:02d}",
        issued_at=datetime(2026, 11, 23, 8, 0, 0, tzinfo=UTC),
        reason="colombo-hub-dispatch",
    )


class TestDispatcherUndoStack:
    """Red-team tests for linked-node `DispatcherUndoStack`."""

    def test_empty_stack_invariants_and_errors(self) -> None:
        stack: DispatcherUndoStack[DispatchCommand] = DispatcherUndoStack()
        assert len(stack) == 0
        assert stack.is_empty() is True
        assert bool(stack) is False

        with pytest.raises(EmptyStructureError):
            stack.pop()
        with pytest.raises(EmptyStructureError):
            stack.peek()

    @pytest.mark.parametrize("bad_depth", [0, -1, -50])
    def test_invalid_max_depth_raises_value_error(self, bad_depth: int) -> None:
        with pytest.raises(ValueError):
            DispatcherUndoStack[str](max_depth=bad_depth)

    def test_single_item_push_peek_pop_lifecycle(self) -> None:
        stack: DispatcherUndoStack[DispatchCommand] = DispatcherUndoStack()
        cmd = _make_command(1)

        stack.push(cmd)
        assert len(stack) == 1
        assert stack.is_empty() is False
        assert bool(stack) is True
        assert stack.peek() == cmd
        assert len(stack) == 1  # peek must be non-destructive

        assert stack.pop() == cmd
        assert len(stack) == 0
        assert stack.is_empty() is True

        with pytest.raises(EmptyStructureError):
            stack.pop()

    def test_strict_lifo_ordering_and_interleaved_ops(self) -> None:
        stack: DispatcherUndoStack[DispatchCommand] = DispatcherUndoStack()
        commands = [_make_command(i) for i in range(5)]

        stack.push(commands[0])
        stack.push(commands[1])
        assert stack.pop() == commands[1]

        stack.push(commands[2])
        stack.push(commands[3])
        stack.push(commands[4])

        assert len(stack) == 4
        assert stack.peek() == commands[4]
        assert [stack.pop() for _ in range(4)] == [
            commands[4],
            commands[3],
            commands[2],
            commands[0],
        ]
        assert stack.is_empty() is True

    def test_max_depth_guard_preserves_existing_items(self) -> None:
        stack: DispatcherUndoStack[str] = DispatcherUndoStack(max_depth=2)
        stack.push("A")
        stack.push("B")

        with pytest.raises(InvalidCommandError):
            stack.push("C")

        assert len(stack) == 2
        assert stack.pop() == "B"
        assert stack.pop() == "A"

    def test_clear_empties_stack_and_allows_reuse(self) -> None:
        stack: DispatcherUndoStack[int] = DispatcherUndoStack()
        for i in range(500):
            stack.push(i)
        assert len(stack) == 500

        stack.clear()
        assert len(stack) == 0
        assert stack.is_empty() is True

        with pytest.raises(EmptyStructureError):
            stack.pop()

        stack.push(99)
        assert stack.peek() == 99
        assert stack.pop() == 99

    def test_pop_severs_references_for_immediate_gc(self) -> None:
        """Popped payloads must become immediately garbage-collectable."""
        stack: DispatcherUndoStack[_TrackedPayload] = DispatcherUndoStack()
        p1 = _TrackedPayload("first")
        p2 = _TrackedPayload("second")
        ref_p2 = weakref.ref(p2)

        stack.push(p1)
        stack.push(p2)
        del p2

        popped = stack.pop()
        assert popped.label == "second"
        del popped
        gc.collect()

        assert ref_p2() is None
        assert stack.pop() is p1

    def test_tracemalloc_no_memory_leak_over_10k_push_pop_cycles(self) -> None:
        """10,000 push/pop cycles must leave near-zero net retained allocations."""
        stack: DispatcherUndoStack[str] = DispatcherUndoStack()

        # Warm up interpreter / allocator caches
        for i in range(200):
            stack.push(f"warmup-{i}")
        for _ in range(200):
            stack.pop()
        gc.collect()

        tracemalloc.start()
        try:
            snap_before = tracemalloc.take_snapshot()

            # 10,000 push/pop cycles (both single-step and batched)
            for i in range(5_000):
                stack.push(f"cmd-{i}")
                _ = stack.pop()

            for i in range(5_000):
                stack.push(f"batch-{i}")
            for _ in range(5_000):
                _ = stack.pop()

            assert stack.is_empty() is True
            gc.collect()
            snap_after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        stats = snap_after.compare_to(snap_before, "lineno")
        net_bytes_diff = sum(stat.size_diff for stat in stats)
        # Allow a generous 64 KiB tolerance for Python internals; a real node leak
        # across 10,000 objects would retain > 500 KiB.
        assert net_bytes_diff < 64 * 1024, f"Potential memory leak detected: {net_bytes_diff} bytes"


class TestValidateBatchCommandBrackets:
    """Red-team tests for `validate_batch_command_brackets`."""

    @pytest.mark.parametrize(
        "expr",
        [
            "",
            "ASSIGN P-101 D-07",
            "()",
            "[]",
            "{}",
            "()[]{}",
            "{[()]}",
            "{batch:[ASSIGN(P-1,D-1),REROUTE(P-2,Z-CMB)]}",
            "((([[[{{{}}}]]])))",
            "(" * 500 + ")" * 500,
        ],
    )
    def test_valid_expressions_return_true(self, expr: str) -> None:
        assert validate_batch_command_brackets(expr) is True

    @pytest.mark.parametrize(
        "expr",
        [
            "(",
            ")",
            "[",
            "]",
            "{",
            "}",
            ")(",
            "([)]",
            "{[}]",
            "(()",
            "())",
            "[(])",
            "{batch:[ASSIGN(P-1,D-1)]",
            "ASSIGN(P-1,D-1))",
            "{batch:[ASSIGN(P-1,D-1})]}",
            "(" * 500 + ")" * 499,
        ],
    )
    def test_malformed_expressions_return_false(self, expr: str) -> None:
        assert validate_batch_command_brackets(expr) is False
