"""Tighten client_message_id uniqueness to user scope and add active-turn pagination index.

Revision ID: 20261205_0004_fix_phase1_f8_indexes
Revises: 20261205_0003_fix_phase1_turns
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261205_0004_fix_phase1_f8_indexes"
down_revision: str | None = "20261205_0003_fix_phase1_turns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Switch client_message_id uniqueness to user scope and index active turns descending."""
    # Widen Alembic's default VARCHAR(32) version_num column to accommodate 35-char revision IDs.
    op.alter_column(
        "alembic_version",
        "version_num",
        type_=sa.String(length=128),
        existing_nullable=False,
    )
    op.drop_index("uq_messages_user_conversation_client_message", table_name="messages")
    op.create_index(
        "uq_messages_user_client_message",
        "messages",
        ["user_id", "client_message_id"],
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )
    op.create_index(
        "ix_turns_active_conversation_turn_no_desc",
        "turns",
        ["user_id", "conversation_id", sa.text("turn_no DESC")],
        unique=False,
        postgresql_where=sa.text("status = 'normal' AND is_active = TRUE"),
    )


def downgrade() -> None:
    """Restore conversation-scoped client_message_id uniqueness and drop pagination index."""
    op.drop_index("ix_turns_active_conversation_turn_no_desc", table_name="turns")
    op.drop_index("uq_messages_user_client_message", table_name="messages")
    op.create_index(
        "uq_messages_user_conversation_client_message",
        "messages",
        ["user_id", "conversation_id", "client_message_id"],
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )
