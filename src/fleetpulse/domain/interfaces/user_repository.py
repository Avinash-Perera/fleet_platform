"""UserRepository SOLID Protocol interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from fleetpulse.domain.models.user_account import UserAccount


@runtime_checkable
class UserRepository(Protocol):
    """Async persistence contract for user accounts."""

    async def get_by_email(self, email: str) -> UserAccount | None:
        """Fetch an account by (case-insensitive) email, or `None`."""
        ...

    async def get_by_id(self, user_id: str) -> UserAccount | None:
        """Fetch an account by identifier, or `None`."""
        ...

    async def create_user(self, account: UserAccount) -> UserAccount:
        """Persist a new account; raises `DuplicateEmailError` on email conflict."""
        ...


__all__ = ["UserRepository"]
