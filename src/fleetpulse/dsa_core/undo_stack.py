"""Custom linked-node LIFO undo stack and command bracket validator.

Milestone 1A — Day 1 (Udemy Section 10: LIFO Stacks).
"""

from __future__ import annotations

from fleetpulse.exceptions import EmptyStructureError, InvalidCommandError

_CLOSING_TO_OPENING: dict[str, str] = {
    ")": "(",
    "]": "[",
    "}": "{",
}
_OPENING_BRACKETS: frozenset[str] = frozenset(_CLOSING_TO_OPENING.values())


class _StackNode[T]:
    """Internal singly-linked node for `DispatcherUndoStack`.

    Uses `__slots__` to eliminate per-node `__dict__` overhead (Python's equivalent
    of a `private static class Node<T>` in Java).
    """

    __slots__ = ("next", "value")

    value: T
    next: _StackNode[T] | None

    def __init__(self, value: T, next_node: _StackNode[T] | None = None) -> None:
        """Initialize a node holding `value` and pointing to `next_node`."""
        self.value = value
        self.next = next_node


class DispatcherUndoStack[T]:
    """Custom linked-node LIFO stack for undoable dispatch operations.

    Backed by `_StackNode[T]` pointers for strict O(1) operations and explicit
    garbage-collection reference severing on pop and clear.
    """

    _top: _StackNode[T] | None
    _size: int
    _max_depth: int | None

    def __init__(self, max_depth: int | None = None) -> None:
        """Initialize an empty LIFO stack with an optional maximum depth guard.

        Raises:
            ValueError: If `max_depth` is provided and `<= 0`.
        """
        if max_depth is not None and max_depth <= 0:
            raise ValueError("max_depth must be strictly positive when provided.")

        self._top = None
        self._size = 0
        self._max_depth = max_depth

    def push(self, item: T) -> None:
        """Push `item` onto the top of the stack in O(1) time.

        Raises:
            InvalidCommandError: If `max_depth` is set and the stack is full.
        """
        if self._max_depth is not None and self._size >= self._max_depth:
            raise InvalidCommandError(
                f"Undo stack reached max_depth={self._max_depth}; cannot push item."
            )

        self._top = _StackNode(value=item, next_node=self._top)
        self._size += 1

    def pop(self) -> T:
        """Remove and return the top item in O(1) time, severing `node.next = None`.

        Raises:
            EmptyStructureError: If the stack is empty.
        """
        if self._top is None:
            raise EmptyStructureError("Cannot pop from an empty DispatcherUndoStack.")

        popped_node = self._top
        self._top = popped_node.next
        popped_node.next = None  # Sever chain reference for immediate GC
        self._size -= 1
        return popped_node.value

    def peek(self) -> T:
        """Return the top item without removing it in O(1) time.

        Raises:
            EmptyStructureError: If the stack is empty.
        """
        if self._top is None:
            raise EmptyStructureError("Cannot peek an empty DispatcherUndoStack.")
        return self._top.value

    def is_empty(self) -> bool:
        """Return `True` if the stack contains zero items (O(1) time)."""
        return self._size == 0

    def clear(self) -> None:
        """Iteratively sever all node references and reset the stack to empty (O(n) time)."""
        current = self._top
        while current is not None:
            next_node = current.next
            current.next = None
            current = next_node

        self._top = None
        self._size = 0

    def __len__(self) -> int:
        """Return the number of items currently on the stack (O(1) time)."""
        return self._size

    def __bool__(self) -> bool:
        """Return `True` iff the stack is non-empty (O(1) time)."""
        return self._size > 0


def validate_batch_command_brackets(expr: str) -> bool:
    """Validate balanced `()`, `[]`, and `{}` nesting in a batch command expression.

    Time Complexity: O(n) where `n = len(expr)`.
    Space Complexity: O(n) worst-case stack depth.
    """
    stack: DispatcherUndoStack[str] = DispatcherUndoStack()

    for char in expr:
        if char in _OPENING_BRACKETS:
            stack.push(char)
        elif char in _CLOSING_TO_OPENING and (
            stack.is_empty() or stack.pop() != _CLOSING_TO_OPENING[char]
        ):
            return False

    return stack.is_empty()


__all__ = [
    "DispatcherUndoStack",
    "validate_batch_command_brackets",
]
