"""Create the Phase 1 User, Conversation, and Message schema.

Revision ID: 20260726_0001
Revises:
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260726_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

record_status = postgresql.ENUM(
    "normal",
    "deleted",
    name="record_status",
    create_type=False,
)
user_role = postgresql.ENUM(
    "user",
    "admin",
    name="user_role",
    create_type=False,
)
agent_status = postgresql.ENUM(
    "idle",
    "running",
    "failed",
    name="agent_status",
    create_type=False,
)
message_role = postgresql.ENUM(
    "user",
    "assistant",
    "tool",
    name="message_role",
    create_type=False,
)


def upgrade() -> None:
    """Create native enums, tables, constraints, and indexes."""
    bind = op.get_bind()
    record_status.create(bind, checkfirst=False)
    user_role.create(bind, checkfirst=False)
    agent_status.create(bind, checkfirst=False)
    message_role.create(bind, checkfirst=False)

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("role", user_role, server_default="user", nullable=False),
        sa.Column("status", record_status, server_default="normal", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_table(
        "conversations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("agent_status", agent_status, server_default="idle", nullable=False),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("agent_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("agent_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", record_status, server_default="normal", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_conversations_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
    )
    op.create_index(
        "ix_conversations_user_status_updated_desc",
        "conversations",
        ["user_id", "status", sa.text("updated_at DESC")],
        unique=False,
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("conversation_id", sa.BigInteger(), nullable=False),
        sa.Column("sequence_no", sa.BigInteger(), nullable=False),
        sa.Column("role", message_role, nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("tool_calls", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("tool_call_id", sa.String(length=200), nullable=True),
        sa.Column("request_message_id", sa.BigInteger(), nullable=True),
        sa.Column("client_message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", record_status, server_default="normal", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            """
            (
                role = 'user'
                AND content IS NOT NULL
                AND client_message_id IS NOT NULL
                AND tool_calls IS NULL
                AND tool_call_id IS NULL
                AND request_message_id IS NULL
                AND provider_state IS NULL
            )
            OR
            (
                role = 'assistant'
                AND request_message_id IS NOT NULL
                AND client_message_id IS NULL
                AND tool_call_id IS NULL
                AND (content IS NOT NULL OR tool_calls IS NOT NULL)
            )
            OR
            (
                role = 'tool'
                AND request_message_id IS NOT NULL
                AND tool_call_id IS NOT NULL
                AND content IS NOT NULL
                AND client_message_id IS NULL
                AND tool_calls IS NULL
                AND provider_state IS NULL
            )
            """,
            name="message_role_shape",
        ),
        sa.CheckConstraint(
            "content IS NULL OR jsonb_typeof(content) = 'string'",
            name="message_content_json_string",
        ),
        sa.CheckConstraint(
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
        sa.CheckConstraint(
            "provider_state IS NULL OR jsonb_typeof(provider_state) = 'object'",
            name="message_provider_state_json_object",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="message_metadata_json_object",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="fk_messages_conversation_id_conversations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["request_message_id"],
            ["messages.id"],
            name="fk_messages_request_message_id_messages",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_messages_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
        sa.UniqueConstraint(
            "conversation_id",
            "sequence_no",
            name="uq_messages_conversation_sequence",
        ),
    )
    op.create_index(
        "ix_messages_user_conversation_request_sequence",
        "messages",
        ["user_id", "conversation_id", "request_message_id", "sequence_no"],
        unique=False,
    )
    op.create_index(
        "ix_messages_user_conversation_status_sequence",
        "messages",
        ["user_id", "conversation_id", "status", "sequence_no"],
        unique=False,
    )
    op.create_index(
        "uq_messages_conversation_tool_call",
        "messages",
        ["conversation_id", "tool_call_id"],
        unique=True,
        postgresql_where=sa.text("role = 'tool' AND tool_call_id IS NOT NULL"),
    )
    op.create_index(
        "uq_messages_user_conversation_client_message",
        "messages",
        ["user_id", "conversation_id", "client_message_id"],
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop tables before their PostgreSQL enum types."""
    op.drop_index("uq_messages_user_conversation_client_message", table_name="messages")
    op.drop_index("uq_messages_conversation_tool_call", table_name="messages")
    op.drop_index("ix_messages_user_conversation_status_sequence", table_name="messages")
    op.drop_index("ix_messages_user_conversation_request_sequence", table_name="messages")
    op.drop_table("messages")
    op.drop_index(
        "ix_conversations_user_status_updated_desc",
        table_name="conversations",
    )
    op.drop_table("conversations")
    op.drop_table("users")

    bind = op.get_bind()
    message_role.drop(bind, checkfirst=False)
    agent_status.drop(bind, checkfirst=False)
    user_role.drop(bind, checkfirst=False)
    record_status.drop(bind, checkfirst=False)
