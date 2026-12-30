"""In-memory `UserRepository` for offline tests."""

from __future__ import annotations

from dataclasses import replace

from fleetpulse.domain.models import UserAccount
from fleetpulse.exceptions import ConflictError, DuplicateEmailError


class InMemoryUserRepository:
    """Dict-backed user store with case-insensitive unique emails."""

    def __init__(self) -> None:
        self._by_id: dict[str, UserAccount] = {}
        self._by_email: dict[str, str] = {}

    async def get_by_email(self, email: str) -> UserAccount | None:
        user_id = self._by_email.get(email.strip().lower())
        return self._by_id[user_id] if user_id is not None else None

    async def get_by_id(self, user_id: str) -> UserAccount | None:
        return self._by_id.get(user_id)

    async def create_user(self, account: UserAccount) -> UserAccount:
        normalized = replace(account, email=account.email.strip().lower())
        if normalized.email in self._by_email:
            raise DuplicateEmailError(normalized.email)
        if normalized.user_id in self._by_id:
            raise ConflictError(f"User already exists: {normalized.user_id}")
        self._by_id[normalized.user_id] = normalized
        self._by_email[normalized.email] = normalized.user_id
        return normalized


__all__ = ["InMemoryUserRepository"]
