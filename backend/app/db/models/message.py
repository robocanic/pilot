"""Message ORM model."""

from __future__ import annotations

from uuid import UUID

from backend.app.agent import MessageRole
from backend.app.db.base import AuditMixin, Base, enum_values
from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Identity,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM as PostgreSQLEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column


class Message(AuditMixin, Base):
    """One complete, persisted user, assistant, or tool message."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("sequence_no > 0", name="sequence_no_positive"),
        UniqueConstraint(
            "conversation_id",
            "sequence_no",
            name="uq_messages_conversation_sequence",
        ),
        CheckConstraint(
            """
            (
                role = 'user'
                AND content IS NOT NULL
                AND client_message_id IS NOT NULL
                AND tool_calls IS NULL
                AND tool_call_id IS NULL
                AND request_message_id IS NULL
                AND turn_id IS NULL
                AND provider_state IS NULL
            )
            OR
            (
                role = 'assistant'
                AND request_message_id IS NOT NULL
                AND turn_id IS NOT NULL
                AND client_message_id IS NULL
                AND tool_call_id IS NULL
                AND (content IS NOT NULL OR tool_calls IS NOT NULL)
            )
            OR
            (
                role = 'tool'
                AND request_message_id IS NOT NULL
                AND turn_id IS NOT NULL
                AND tool_call_id IS NOT NULL
                AND content IS NOT NULL
                AND client_message_id IS NULL
                AND tool_calls IS NULL
                AND provider_state IS NULL
            )
            """,
            name="message_role_shape",
        ),
        CheckConstraint(
            "content IS NULL OR jsonb_typeof(content) = 'string'",
            name="message_content_json_string",
        ),
        CheckConstraint(
            """
            tool_calls IS NULL
            OR CASE
                WHEN jsonb_typeof(tool_calls) = 'array'
                THEN jsonb_array_length(tool_calls) > 0
                ELSE FALSE
            END
            """,
            name="message_tool_calls_json_array",
        ),
        CheckConstraint(
            "provider_state IS NULL OR jsonb_typeof(provider_state) = 'object'",
            name="message_provider_state_json_object",
        ),
        CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="message_metadata_json_object",
        ),
        Index(
            "ix_messages_user_conversation_status_sequence",
            "user_id",
            "conversation_id",
            "status",
            "sequence_no",
        ),
        Index(
            "ix_messages_user_conversation_request_sequence",
            "user_id",
            "conversation_id",
            "request_message_id",
            "sequence_no",
        ),
        Index(
            "ix_messages_user_conversation_turn_sequence",
            "user_id",
            "conversation_id",
            "turn_id",
            "sequence_no",
        ),
        Index(
            "uq_messages_user_client_message",
            "user_id",
            "client_message_id",
            unique=True,
            postgresql_where=text("client_message_id IS NOT NULL"),
        ),
        Index(
            "uq_messages_turn_tool_call",
            "turn_id",
            "tool_call_id",
            unique=True,
            postgresql_where=text("role = 'tool' AND tool_call_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sequence_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    role: Mapped[MessageRole] = mapped_column(
        PostgreSQLEnum(
            MessageRole,
            name="message_role",
            create_type=False,
            values_callable=enum_values,
        ),
        nullable=False,
    )
    content: Mapped[str | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    tool_calls: Mapped[list[dict[str, JsonValue]] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )
    tool_call_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    request_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    turn_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    client_message_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    provider_state: Mapped[dict[str, JsonValue] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )
    message_metadata: Mapped[dict[str, JsonValue]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
