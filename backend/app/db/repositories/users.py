"""User persistence with explicit tenant-key lookup and locking."""

from __future__ import annotations

from backend.app.db.base import RecordStatus, UserRole
from backend.app.db.entities import UserRecord
from backend.app.db.models import User
from backend.app.db.repositories.mappers import to_user_record
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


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

    async def ensure_dev_user(
        self,
        *,
        user_id: int,
        display_name: str,
        role: UserRole = UserRole.USER,
        email: str | None = None,
    ) -> UserRecord:
        """Upsert a fixed development identity using legal ALWAYS-identity syntax."""
        await self._session.execute(
            text(
                """
                INSERT INTO users (id, email, display_name, role, status)
                OVERRIDING SYSTEM VALUE
                VALUES (
                    :user_id,
                    :email,
                    :display_name,
                    CAST(:role AS user_role),
                    CAST(:status AS record_status)
                )
                ON CONFLICT (id) DO UPDATE
                SET email = EXCLUDED.email,
                    display_name = EXCLUDED.display_name,
                    role = EXCLUDED.role,
                    status = EXCLUDED.status,
                    updated_at = clock_timestamp()
                """
            ),
            {
                "user_id": user_id,
                "email": email,
                "display_name": display_name,
                "role": role.value,
                "status": RecordStatus.NORMAL.value,
            },
        )
        await self._session.execute(
            text(
                """
                SELECT setval(
                    'users_id_seq',
                    GREATEST(
                        (SELECT COALESCE(MAX(id), 1) FROM users),
                        (SELECT last_value FROM users_id_seq)
                    ),
                    true
                )
                """
            )
        )
        record = await self.get_normal_by_id(user_id)
        if record is None:
            raise RuntimeError("development user upsert did not produce a normal user")
        return record
