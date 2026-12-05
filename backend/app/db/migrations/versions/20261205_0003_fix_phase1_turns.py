"""Add turns table, backfill historical turns, and drop all physical foreign keys.

Revision ID: 20261205_0003_fix_phase1_turns
Revises: 20260809_0002_phase15_auth
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261205_0003_fix_phase1_turns"
down_revision: str | None = "20260809_0002_phase15_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

record_status = postgresql.ENUM(
    "normal",
    "deleted",
    name="record_status",
    create_type=False,
)
turn_status = postgresql.ENUM(
    "running",
    "completed",
    "failed",
    name="turn_status",
    create_type=False,
)

LEGACY_MESSAGE_ROLE_SHAPE_SQL = """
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
"""

TURN_MESSAGE_ROLE_SHAPE_SQL = """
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
"""

TURN_TERMINAL_SHAPE_SQL = """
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

BACKFILL_TURNS_SQL = """
WITH user_turns AS (
    SELECT
        u.id AS request_message_id,
        u.user_id,
        u.conversation_id,
        u.sequence_no,
        u.status AS user_status,
        u.created_at AS user_created_at,
        u.updated_at AS user_updated_at,
        c.status AS conversation_status,
        c.agent_status,
        c.last_error_code,
        c.last_error_message,
        c.agent_started_at,
        c.agent_finished_at,
        ROW_NUMBER() OVER (
            PARTITION BY u.conversation_id
            ORDER BY u.sequence_no ASC, u.id ASC
        ) AS turn_no,
        MAX(u.sequence_no) OVER (
            PARTITION BY u.conversation_id
        ) AS latest_any_seq,
        MAX(CASE WHEN u.status = 'normal' THEN u.sequence_no END) OVER (
            PARTITION BY u.conversation_id
        ) AS latest_normal_seq
    FROM messages AS u
    JOIN conversations AS c ON c.id = u.conversation_id
    WHERE u.role = 'user'
),
turn_stats AS (
    SELECT
        ut.*,
        COALESCE(agg.model_calls, 0) AS model_calls,
        COALESCE(agg.tool_calls, 0) AS tool_calls,
        agg.last_msg_created_at,
        final_msg.id AS final_message_id,
        final_msg.created_at AS final_msg_created_at
    FROM user_turns AS ut
    LEFT JOIN LATERAL (
        SELECT
            CAST(COUNT(*) FILTER (WHERE m.role = 'assistant') AS INTEGER) AS model_calls,
            CAST(COUNT(*) FILTER (WHERE m.role = 'tool') AS INTEGER) AS tool_calls,
            MAX(m.created_at) AS last_msg_created_at
        FROM messages AS m
        WHERE m.conversation_id = ut.conversation_id
          AND m.request_message_id = ut.request_message_id
    ) AS agg ON TRUE
    LEFT JOIN LATERAL (
        SELECT am.id, am.created_at
        FROM messages AS am
        WHERE am.conversation_id = ut.conversation_id
          AND am.request_message_id = ut.request_message_id
          AND am.role = 'assistant'
          AND am.tool_calls IS NULL
        ORDER BY am.sequence_no DESC, am.id DESC
        LIMIT 1
    ) AS final_msg ON TRUE
),
resolved AS (
    SELECT
        ts.user_id,
        ts.conversation_id,
        ts.turn_no,
        ts.request_message_id,
        ts.final_message_id,
        CAST(
            CASE
                WHEN ts.final_message_id IS NOT NULL THEN 'completed'
                WHEN ts.conversation_status = 'normal'
                     AND ts.user_status = 'normal'
                     AND ts.agent_status = 'running'
                     AND ts.sequence_no = ts.latest_normal_seq
                THEN 'running'
                ELSE 'failed'
            END AS turn_status
        ) AS turn_status,
        CASE
            WHEN ts.final_message_id IS NULL
                 AND ts.conversation_status = 'normal'
                 AND ts.user_status = 'normal'
                 AND ts.agent_status = 'running'
                 AND ts.sequence_no = ts.latest_normal_seq
            THEN COALESCE(ts.agent_started_at, ts.user_created_at)
            ELSE ts.user_created_at
        END AS started_at,
        CASE
            WHEN ts.final_message_id IS NOT NULL THEN
                COALESCE(ts.final_msg_created_at, ts.last_msg_created_at, ts.user_created_at)
            WHEN ts.conversation_status = 'normal'
                 AND ts.user_status = 'normal'
                 AND ts.agent_status = 'running'
                 AND ts.sequence_no = ts.latest_normal_seq
            THEN NULL
            WHEN ts.sequence_no = ts.latest_any_seq THEN
                COALESCE(ts.agent_finished_at, ts.last_msg_created_at, ts.user_created_at)
            ELSE
                COALESCE(ts.last_msg_created_at, ts.user_created_at)
        END AS finished_at,
        ts.model_calls,
        ts.tool_calls,
        CASE
            WHEN ts.final_message_id IS NOT NULL THEN NULL
            WHEN ts.conversation_status = 'normal'
                 AND ts.user_status = 'normal'
                 AND ts.agent_status = 'running'
                 AND ts.sequence_no = ts.latest_normal_seq
            THEN NULL
            WHEN ts.sequence_no = ts.latest_any_seq THEN
                COALESCE(NULLIF(ts.last_error_code, ''), 'migrated_incomplete')
            ELSE 'migrated_incomplete'
        END AS error_code,
        CASE
            WHEN ts.final_message_id IS NOT NULL THEN NULL
            WHEN ts.conversation_status = 'normal'
                 AND ts.user_status = 'normal'
                 AND ts.agent_status = 'running'
                 AND ts.sequence_no = ts.latest_normal_seq
            THEN NULL
            WHEN ts.sequence_no = ts.latest_any_seq THEN
                COALESCE(
                    NULLIF(ts.last_error_message, ''),
                    'Historical turn did not complete.'
                )
            ELSE 'Historical turn did not complete.'
        END AS error_message,
        ts.user_status,
        ts.user_created_at,
        ts.user_updated_at
    FROM turn_stats AS ts
)
INSERT INTO turns (
    user_id,
    conversation_id,
    turn_no,
    parent_turn_id,
    request_message_id,
    attempt_no,
    is_active,
    final_message_id,
    turn_status,
    provider,
    model,
    started_at,
    first_token_at,
    finished_at,
    model_calls,
    tool_calls,
    input_tokens,
    output_tokens,
    total_tokens,
    error_code,
    error_message,
    status,
    created_at,
    updated_at
)
SELECT
    r.user_id,
    r.conversation_id,
    r.turn_no,
    NULL,
    r.request_message_id,
    1,
    TRUE,
    r.final_message_id,
    r.turn_status,
    'unknown',
    'unknown',
    r.started_at,
    NULL,
    r.finished_at,
    r.model_calls,
    r.tool_calls,
    NULL,
    NULL,
    NULL,
    r.error_code,
    r.error_message,
    r.user_status,
    r.user_created_at,
    COALESCE(r.finished_at, r.user_updated_at)
FROM resolved AS r
ORDER BY r.conversation_id ASC, r.turn_no ASC
"""

CHAIN_PARENT_TURNS_SQL = """
UPDATE turns AS child
SET parent_turn_id = parent.id
FROM turns AS parent
WHERE parent.conversation_id = child.conversation_id
  AND parent.turn_no = child.turn_no - 1
"""

BACKFILL_MESSAGE_TURN_IDS_SQL = """
UPDATE messages AS m
SET turn_id = t.id
FROM turns AS t
WHERE m.role IN ('assistant', 'tool')
  AND m.conversation_id = t.conversation_id
  AND m.request_message_id = t.request_message_id
  AND t.attempt_no = 1
"""


def upgrade() -> None:
    """Create turns, backfill history, switch tool_call uniqueness, and drop physical FKs."""
    bind = op.get_bind()
    turn_status.create(bind, checkfirst=False)

    op.create_table(
        "turns",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("conversation_id", sa.BigInteger(), nullable=False),
        sa.Column("turn_no", sa.BigInteger(), nullable=False),
        sa.Column("parent_turn_id", sa.BigInteger(), nullable=True),
        sa.Column("request_message_id", sa.BigInteger(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("final_message_id", sa.BigInteger(), nullable=True),
        sa.Column("turn_status", turn_status, nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_token_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("model_calls", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("tool_calls", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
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
        sa.CheckConstraint("turn_no > 0", name="turn_no_positive"),
        sa.CheckConstraint("attempt_no > 0", name="attempt_no_positive"),
        sa.CheckConstraint(TURN_TERMINAL_SHAPE_SQL, name="terminal_shape"),
        sa.PrimaryKeyConstraint("id", name="pk_turns"),
        sa.UniqueConstraint(
            "conversation_id",
            "turn_no",
            name="uq_turns_conversation_turn_no",
        ),
        sa.UniqueConstraint(
            "conversation_id",
            "request_message_id",
            "attempt_no",
            name="uq_turns_conversation_request_attempt",
        ),
    )
    op.create_index(
        "uq_turns_active_request_message",
        "turns",
        ["request_message_id"],
        unique=True,
        postgresql_where=sa.text("status = 'normal' AND is_active = TRUE"),
    )
    op.create_index(
        "uq_turns_conversation_running",
        "turns",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'normal' AND turn_status = 'running'"),
    )
    op.create_index(
        "ix_turns_user_conversation_status_turn_no_desc",
        "turns",
        ["user_id", "conversation_id", "status", sa.text("turn_no DESC")],
        unique=False,
    )
    op.create_index(
        "ix_turns_user_conversation_active_parent",
        "turns",
        ["user_id", "conversation_id", "is_active", "parent_turn_id"],
        unique=False,
    )
    op.create_index(
        "ix_turns_analytics_created_status_model",
        "turns",
        ["created_at", "turn_status", "provider", "model"],
        unique=False,
    )

    op.add_column("messages", sa.Column("turn_id", sa.BigInteger(), nullable=True))
    op.create_index(
        "ix_messages_user_conversation_turn_sequence",
        "messages",
        ["user_id", "conversation_id", "turn_id", "sequence_no"],
        unique=False,
    )

    op.execute(sa.text(BACKFILL_TURNS_SQL))
    op.execute(sa.text(CHAIN_PARENT_TURNS_SQL))
    op.execute(sa.text(BACKFILL_MESSAGE_TURN_IDS_SQL))

    op.drop_constraint("message_role_shape", "messages", type_="check")
    op.create_check_constraint(
        "message_role_shape",
        "messages",
        TURN_MESSAGE_ROLE_SHAPE_SQL,
    )

    op.drop_index("uq_messages_conversation_tool_call", table_name="messages")
    op.create_index(
        "uq_messages_turn_tool_call",
        "messages",
        ["turn_id", "tool_call_id"],
        unique=True,
        postgresql_where=sa.text("role = 'tool' AND tool_call_id IS NOT NULL"),
    )

    op.drop_constraint(
        "fk_conversations_user_id_users",
        "conversations",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_messages_user_id_users",
        "messages",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_messages_conversation_id_conversations",
        "messages",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_messages_request_message_id_messages",
        "messages",
        type_="foreignkey",
    )


def downgrade() -> None:
    """Restore physical foreign keys, legacy message constraints, and drop turns."""
    op.create_foreign_key(
        "fk_messages_request_message_id_messages",
        "messages",
        "messages",
        ["request_message_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_messages_conversation_id_conversations",
        "messages",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_messages_user_id_users",
        "messages",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_conversations_user_id_users",
        "conversations",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_index("uq_messages_turn_tool_call", table_name="messages")
    op.create_index(
        "uq_messages_conversation_tool_call",
        "messages",
        ["conversation_id", "tool_call_id"],
        unique=True,
        postgresql_where=sa.text("role = 'tool' AND tool_call_id IS NOT NULL"),
    )

    op.drop_constraint("message_role_shape", "messages", type_="check")
    op.create_check_constraint(
        "message_role_shape",
        "messages",
        LEGACY_MESSAGE_ROLE_SHAPE_SQL,
    )

    op.drop_index("ix_messages_user_conversation_turn_sequence", table_name="messages")
    op.drop_column("messages", "turn_id")

    op.drop_index("ix_turns_analytics_created_status_model", table_name="turns")
    op.drop_index("ix_turns_user_conversation_active_parent", table_name="turns")
    op.drop_index("ix_turns_user_conversation_status_turn_no_desc", table_name="turns")
    op.drop_index("uq_turns_conversation_running", table_name="turns")
    op.drop_index("uq_turns_active_request_message", table_name="turns")
    op.drop_table("turns")

    bind = op.get_bind()
    turn_status.drop(bind, checkfirst=False)
