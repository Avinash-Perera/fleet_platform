"""PostgreSQL implementation of `UserRepository`."""

from __future__ import annotations

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from fleetpulse.domain.models import UserAccount
from fleetpulse.exceptions import DuplicateEmailError
from fleetpulse.repositories._mappers import user_to_domain
from fleetpulse.repositories.orm_models import UserModel


class PostgresUserRepository:
    """Session-scoped user store; emails are normalised to lowercase."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_email(self, email: str) -> UserAccount | None:
        stmt = select(UserModel).where(UserModel.email == email.strip().lower())
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return user_to_domain(row) if row is not None else None

    async def get_by_id(self, user_id: str) -> UserAccount | None:
        row = await self._session.get(UserModel, user_id)
        return user_to_domain(row) if row is not None else None

    async def create_user(self, account: UserAccount) -> UserAccount:
        normalized = replace(account, email=account.email.strip().lower())
        row = UserModel(
            user_id=normalized.user_id,
            email=normalized.email,
            password_hash=normalized.password_hash,
            role=normalized.role.value,
            assigned_zones=sorted(normalized.assigned_zones),
            scopes=sorted(normalized.scopes),
            is_active=normalized.is_active,
            created_at=normalized.created_at,
        )
        try:
            # SAVEPOINT: a unique violation rolls back only this insert, not the caller's tx.
            async with self._session.begin_nested():
                self._session.add(row)
        except IntegrityError as exc:
            raise DuplicateEmailError(normalized.email) from exc
        return user_to_domain(row)


__all__ = ["PostgresUserRepository"]
