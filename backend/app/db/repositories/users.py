"""User persistence with explicit tenant-key lookup and locking."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.app.db.base import RecordStatus, UserRole
from backend.app.db.entities import EmailUnavailable, UserRecord
from backend.app.db.models import User
from backend.app.db.repositories.mappers import to_user_record
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


@runtime_checkable
class _ConstraintNameError(Protocol):
    constraint_name: str | None


def extract_constraint_name(error: IntegrityError) -> str | None:
    """Extract the PostgreSQL constraint name from an IntegrityError cause chain."""
    current: BaseException | None = error.orig
    while current is not None:
        if isinstance(current, _ConstraintNameError):
            return current.constraint_name
        current = current.__cause__
    return None


class UserRepository:
    """Database operations for the tenant boundary."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_normal_by_id(self, user_id: int) -> UserRecord | None:
        statement = select(User).where(
            User.id == user_id,
            User.status == RecordStatus.NORMAL,
        )
        model = await self._session.scalar(statement)
        return to_user_record(model) if model is not None else None

    async def lock_normal_by_id(self, user_id: int) -> UserRecord | None:
        """Acquire the first lock in the frozen User -> Conversation order."""
        statement = (
            select(User)
            .where(User.id == user_id, User.status == RecordStatus.NORMAL)
            .with_for_update()
        )
        model = await self._session.scalar(statement)
        return to_user_record(model) if model is not None else None

    async def get_normal_by_normalized_email(
        self,
        normalized_email: str,
    ) -> UserRecord | None:
        statement = select(User).where(
            User.status == RecordStatus.NORMAL,
            User.email.is_not(None),
            func.lower(User.email) == normalized_email.lower(),
        )
        model = await self._session.scalar(statement)
        return to_user_record(model) if model is not None else None

    async def create_registered_user(
        self,
        *,
        normalized_email: str,
        display_name: str,
        password_hash: SecretStr,
    ) -> UserRecord:
        model = User(
            email=normalized_email,
            display_name=display_name,
            role=UserRole.USER,
            status=RecordStatus.NORMAL,
            password_hash=password_hash.get_secret_value(),
        )
        self._session.add(model)
        try:
            async with self._session.begin_nested():
                await self._session.flush()
        except IntegrityError as error:
            if extract_constraint_name(error) == "uq_users_normal_email_ci":
                raise EmailUnavailable from error
            raise
        return to_user_record(model)

    async def compare_and_swap_password_hash(
        self,
        *,
        user_id: int,
        expected_hash: SecretStr,
        replacement_hash: SecretStr,
    ) -> bool:
        statement = (
            update(User)
            .where(
                User.id == user_id,
                User.status == RecordStatus.NORMAL,
                User.password_hash == expected_hash.get_secret_value(),
            )
            .values(
                password_hash=replacement_hash.get_secret_value(),
                updated_at=func.clock_timestamp(),
            )
            .returning(User.id)
        )
        return (await self._session.scalar(statement)) is not None
