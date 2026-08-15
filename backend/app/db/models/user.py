"""User ORM model."""

from __future__ import annotations

from typing import TYPE_CHECKING

from backend.app.db.base import AuditMixin, Base, UserRole, enum_values
from sqlalchemy import BigInteger, Identity, String
from sqlalchemy.dialects.postgresql import ENUM as PostgreSQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from backend.app.db.models.conversation import Conversation
    from backend.app.db.models.message import Message


class User(AuditMixin, Base):
    """Tenant boundary for all Phase 1 resources."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
    )
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        PostgreSQLEnum(
            UserRole,
            name="user_role",
            create_type=False,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=UserRole.USER.value,
    )

    conversations: Mapped[list[Conversation]] = relationship(
        back_populates="user",
        lazy="raise",
    )
    messages: Mapped[list[Message]] = relationship(
        back_populates="user",
        lazy="raise",
    )
