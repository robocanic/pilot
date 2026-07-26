"""Conversation ORM model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from backend.app.agent import AgentStatus
from backend.app.db.base import AuditMixin, Base, enum_values
from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM as PostgreSQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from backend.app.db.models.message import Message
    from backend.app.db.models.user import User


class Conversation(AuditMixin, Base):
    """Conversation state and current/recent Agent Loop status."""

    __tablename__ = "conversations"
    __table_args__ = (
        Index(
            "ix_conversations_user_status_updated_desc",
            "user_id",
            "status",
            text("updated_at DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    agent_status: Mapped[AgentStatus] = mapped_column(
        PostgreSQLEnum(
            AgentStatus,
            name="agent_status",
            create_type=False,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=AgentStatus.IDLE.value,
    )
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    agent_finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="conversations", lazy="raise")
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        foreign_keys="Message.conversation_id",
        lazy="raise",
        order_by="Message.sequence_no",
    )
