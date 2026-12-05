"""Add multi-worker Turn lease columns, indexes, and stricter CHECK constraints.

Revision ID: 20261205_0005_fix_phase1_f10_backend_hardening
Revises: 20261205_0004_fix_phase1_f8_indexes
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261205_0005_fix_phase1_f10_backend_hardening"
down_revision: str | None = "20261205_0004_fix_phase1_f8_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TURN_TERMINAL_SHAPE_SQL = """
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
"""

_NEW_TURN_TERMINAL_SHAPE_SQL = """
(
    turn_status = 'running'
    AND final_message_id IS NULL
    AND finished_at IS NULL
    AND error_code IS NULL
    AND error_message IS NULL
)
OR
(
    turn_status = 'completed'
    AND final_message_id IS NOT NULL
    AND finished_at IS NOT NULL
    AND error_code IS NULL
    AND error_message IS NULL
)
OR
(
    turn_status = 'failed'
    AND final_message_id IS NULL
    AND finished_at IS NOT NULL
    AND error_code IS NOT NULL
    AND error_message IS NOT NULL
)
"""

_TURN_COUNTERS_NON_NEGATIVE_SQL = """
model_calls >= 0
AND tool_calls >= 0
AND (input_tokens IS NULL OR input_tokens >= 0)
AND (output_tokens IS NULL OR output_tokens >= 0)
AND (total_tokens IS NULL OR total_tokens >= 0)
"""


def upgrade() -> None:
    """Add Turn lease columns, hot-path partial indexes, and stricter CHECK constraints."""
    op.add_column(
        "turns",
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "turns",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_turns_running_lease_expires",
        "turns",
        ["lease_expires_at", "id"],
        unique=False,
        postgresql_where=sa.text("status = 'normal' AND turn_status = 'running'"),
    )
    op.create_index(
        "ix_conversations_running_user",
        "conversations",
        ["user_id", "id"],
        unique=False,
        postgresql_where=sa.text("status = 'normal' AND agent_status = 'running'"),
    )
    op.drop_index("ix_conversations_user_status_updated_desc", table_name="conversations")
    op.create_index(
        "ix_conversations_user_status_updated_desc",
        "conversations",
        ["user_id", "status", sa.text("updated_at DESC"), sa.text("id DESC")],
        unique=False,
    )
    op.drop_constraint(op.f("ck_turns_terminal_shape"), "turns", type_="check")
    op.create_check_constraint(
        op.f("ck_turns_terminal_shape"),
        "turns",
        _NEW_TURN_TERMINAL_SHAPE_SQL,
    )
    op.create_check_constraint(
        op.f("ck_turns_counters_non_negative"),
        "turns",
        _TURN_COUNTERS_NON_NEGATIVE_SQL,
    )
    op.create_check_constraint(
        op.f("ck_messages_sequence_no_positive"),
        "messages",
        "sequence_no > 0",
    )


def downgrade() -> None:
    """Revert F10 lease columns, indexes, and stricter CHECK constraints."""
    op.drop_constraint(op.f("ck_messages_sequence_no_positive"), "messages", type_="check")
    op.drop_constraint(op.f("ck_turns_counters_non_negative"), "turns", type_="check")
    op.drop_constraint(op.f("ck_turns_terminal_shape"), "turns", type_="check")
    op.create_check_constraint(
        op.f("ck_turns_terminal_shape"),
        "turns",
        _OLD_TURN_TERMINAL_SHAPE_SQL,
    )
    op.drop_index("ix_conversations_user_status_updated_desc", table_name="conversations")
    op.create_index(
        "ix_conversations_user_status_updated_desc",
        "conversations",
        ["user_id", "status", sa.text("updated_at DESC")],
        unique=False,
    )
    op.drop_index("ix_conversations_running_user", table_name="conversations")
    op.drop_index("ix_turns_running_lease_expires", table_name="turns")
    op.drop_column("turns", "lease_expires_at")
    op.drop_column("turns", "lease_owner")
