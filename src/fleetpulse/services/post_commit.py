"""After-commit side-effect collector (pure Python, no framework dependencies)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

PostCommitAction = Callable[[], Awaitable[object]]
_DEFAULT_LOGGER = logging.getLogger(__name__)


class PostCommitActions:
    """Queues async cache/broadcast side effects to run strictly AFTER DB commit."""

    def __init__(self) -> None:
        self._actions: list[PostCommitAction] = []

    def add(self, action: PostCommitAction) -> None:
        self._actions.append(action)

    def clear(self) -> None:
        self._actions.clear()

    def __len__(self) -> int:
        return len(self._actions)

    async def run(self, logger: logging.Logger | None = None) -> None:
        """Execute queued actions in FIFO order; log and swallow every exception."""
        log = logger or _DEFAULT_LOGGER
        actions = self._actions
        self._actions = []
        for action in actions:
            try:
                await action()
            except Exception:
                log.exception("Post-commit action %r failed after database commit.", action)


__all__ = ["PostCommitAction", "PostCommitActions"]

