"""PostgreSQL implementation of `UserRepository`."""

from __future__ import annotations

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from fleetpulse.domain.models import UserAccount
from fleetpulse.exceptions import ConflictError, DuplicateEmailError, RepositoryError
from fleetpulse.repositories._mappers import user_to_domain
from fleetpulse.repositories.orm_models import UserModel


class PostgresUserRepository:
    """Session-scoped user store; emails are normalised to lowercase."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_email(self, email: str) -> UserAccount | None:
        stmt = select(UserModel).where(UserModel.email == email.strip().lower())
        try:
            row = (await self._session.execute(stmt)).scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch user by email.") from exc
        return user_to_domain(row) if row is not None else None

    async def get_by_id(self, user_id: str) -> UserAccount | None:
        try:
            row = await self._session.get(UserModel, user_id)
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to fetch user by ID.") from exc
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
            detail = str(exc.orig).lower() if exc.orig is not None else str(exc).lower()
            if "email" in detail:
                raise DuplicateEmailError(normalized.email) from exc
            if "users_pkey" in detail or "user_id" in detail:
                raise ConflictError(f"User already exists: {normalized.user_id}") from exc
            raise DuplicateEmailError(normalized.email) from exc
        except SQLAlchemyError as exc:
            raise RepositoryError("Failed to create user account.") from exc
        return user_to_domain(row)


__all__ = ["PostgresUserRepository"]
