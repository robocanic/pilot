"""Turn ORM model."""

from __future__ import annotations

from datetime import datetime

from backend.app.agent import TurnStatus
from backend.app.db.base import AuditMixin, Base, enum_values
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM as PostgreSQLEnum
from sqlalchemy.orm import Mapped, mapped_column


class Turn(AuditMixin, Base):
    """Authoritative execution record for one Agent Loop turn."""

    __tablename__ = "turns"
    __table_args__ = (
        CheckConstraint("turn_no > 0", name="turn_no_positive"),
        CheckConstraint("attempt_no > 0", name="attempt_no_positive"),
        CheckConstraint(
            """
            (
                turn_status = 'running'
                AND finished_at IS NULL
                AND error_code IS NULL
                AND error_message IS NULL
            )
            OR
            (
                turn_status = 'completed'
                AND finished_at IS NOT NULL
                AND error_code IS NULL
                AND error_message IS NULL
            )
            OR
            (
                turn_status = 'failed'
                AND finished_at IS NOT NULL
                AND error_code IS NOT NULL
            )
            """,
            name="terminal_shape",
        ),
        UniqueConstraint(
            "conversation_id",
            "turn_no",
            name="uq_turns_conversation_turn_no",
        ),
        UniqueConstraint(
            "conversation_id",
            "request_message_id",
            "attempt_no",
            name="uq_turns_conversation_request_attempt",
        ),
        Index(
            "uq_turns_active_request_message",
            "request_message_id",
            unique=True,
            postgresql_where=text("status = 'normal' AND is_active = TRUE"),
        ),
        Index(
            "uq_turns_conversation_running",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'normal' AND turn_status = 'running'"),
        ),
        Index(
            "ix_turns_active_conversation_turn_no_desc",
            "user_id",
            "conversation_id",
            text("turn_no DESC"),
            postgresql_where=text("status = 'normal' AND is_active = TRUE"),
        ),
        Index(
            "ix_turns_user_conversation_status_turn_no_desc",
            "user_id",
            "conversation_id",
            "status",
            text("turn_no DESC"),
        ),
        Index(
            "ix_turns_user_conversation_active_parent",
            "user_id",
            "conversation_id",
            "is_active",
            "parent_turn_id",
        ),
        Index(
            "ix_turns_analytics_created_status_model",
            "created_at",
            "turn_status",
            "provider",
            "model",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    turn_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    parent_turn_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    request_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    final_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    turn_status: Mapped[TurnStatus] = mapped_column(
        PostgreSQLEnum(
            TurnStatus,
            name="turn_status",
            create_type=False,
            values_callable=enum_values,
        ),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    first_token_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    model_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    tool_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
