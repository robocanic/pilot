"""Catalog-level verification of the real PostgreSQL migration."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.asyncio

PREVIOUS_REVISION = "20260809_0002_phase15_auth"
TURNS_REVISION = "20261205_0003_fix_phase1_turns"
F8_REVISION = "20261205_0004_fix_phase1_f8_indexes"
HEAD_REVISION = "20261205_0005_fix_phase1_f10_backend_hardening"


def _alembic_config(database_url: str) -> Config:
    config = Config("backend/alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    return config


async def test_single_head_and_expected_native_schema(
    database_url: str,
    database_engine: AsyncEngine,
) -> None:
    script = ScriptDirectory.from_config(_alembic_config(database_url))
    assert script.get_heads() == [HEAD_REVISION]

    async with database_engine.connect() as connection:
        enum_rows = (
            await connection.execute(
                text(
                    """
                    SELECT typname, array_agg(enumlabel ORDER BY enumsortorder) AS labels
                    FROM pg_type
                    JOIN pg_enum ON pg_enum.enumtypid = pg_type.oid
                    WHERE typname IN (
                        'record_status',
                        'user_role',
                        'agent_status',
                        'message_role',
                        'turn_status'
                    )
                    GROUP BY typname
                    """
                )
            )
        ).mappings()
        enums = {str(row["typname"]): tuple(row["labels"]) for row in enum_rows}
        assert enums == {
            "agent_status": ("idle", "running", "failed"),
            "message_role": ("user", "assistant", "tool"),
            "record_status": ("normal", "deleted"),
            "turn_status": ("running", "completed", "failed"),
            "user_role": ("user", "admin"),
        }

        columns = (
            await connection.execute(
                text(
                    """
                    SELECT
                        table_name,
                        column_name,
                        data_type,
                        is_nullable,
                        is_identity,
                        identity_generation
                    FROM information_schema.columns
                    WHERE table_schema = current_schema()
                        AND table_name IN ('users', 'conversations', 'messages', 'turns')
                    """
                )
            )
        ).mappings()
        by_column = {(str(row["table_name"]), str(row["column_name"])): row for row in columns}
        for table_name in ("users", "conversations", "messages", "turns"):
            identity = by_column[(table_name, "id")]
            assert identity["data_type"] == "bigint"
            assert identity["is_identity"] == "YES"
            assert identity["identity_generation"] == "ALWAYS"
            assert by_column[(table_name, "created_at")]["data_type"] == (
                "timestamp with time zone"
            )
            assert by_column[(table_name, "updated_at")]["data_type"] == (
                "timestamp with time zone"
            )

        assert by_column[("messages", "content")]["data_type"] == "jsonb"
        assert by_column[("messages", "tool_calls")]["data_type"] == "jsonb"
        assert by_column[("messages", "provider_state")]["data_type"] == "jsonb"
        assert by_column[("messages", "turn_id")]["data_type"] == "bigint"
        assert by_column[("messages", "turn_id")]["is_nullable"] == "YES"
        password_hash = by_column[("users", "password_hash")]
        assert password_hash["data_type"] == "character varying"

        assert by_column[("turns", "turn_no")]["data_type"] == "bigint"
        assert by_column[("turns", "parent_turn_id")]["data_type"] == "bigint"
        assert by_column[("turns", "request_message_id")]["data_type"] == "bigint"
        assert by_column[("turns", "attempt_no")]["data_type"] == "integer"
        assert by_column[("turns", "is_active")]["data_type"] == "boolean"
        assert by_column[("turns", "final_message_id")]["data_type"] == "bigint"
        assert by_column[("turns", "started_at")]["data_type"] == "timestamp with time zone"
        assert by_column[("turns", "first_token_at")]["data_type"] == "timestamp with time zone"
        assert by_column[("turns", "finished_at")]["data_type"] == "timestamp with time zone"
        assert by_column[("turns", "input_tokens")]["data_type"] == "bigint"
        assert by_column[("turns", "output_tokens")]["data_type"] == "bigint"
        assert by_column[("turns", "total_tokens")]["data_type"] == "bigint"


async def test_required_indexes_and_constraints_exist(database_engine: AsyncEngine) -> None:
    async with database_engine.connect() as connection:
        fk_count = await connection.scalar(
            text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")
        )
        assert fk_count == 0

        indexes = {
            str(name)
            for name in (
                await connection.scalars(
                    text(
                        """
                        SELECT indexname
                        FROM pg_indexes
                        WHERE schemaname = current_schema()
                            AND tablename IN ('users', 'conversations', 'messages', 'turns')
                        """
                    )
                )
            ).all()
        }
        assert {
            "ix_conversations_user_status_updated_desc",
            "ix_conversations_running_user",
            "ix_messages_user_conversation_status_sequence",
            "ix_messages_user_conversation_request_sequence",
            "ix_messages_user_conversation_turn_sequence",
            "uq_messages_user_client_message",
            "uq_messages_turn_tool_call",
            "uq_users_normal_email_ci",
            "uq_turns_conversation_turn_no",
            "uq_turns_conversation_request_attempt",
            "uq_turns_active_request_message",
            "uq_turns_conversation_running",
            "ix_turns_active_conversation_turn_no_desc",
            "ix_turns_user_conversation_status_turn_no_desc",
            "ix_turns_user_conversation_active_parent",
            "ix_turns_analytics_created_status_model",
            "ix_turns_running_lease_expires",
        } <= indexes
        assert "uq_messages_conversation_tool_call" not in indexes
        assert "uq_messages_user_conversation_client_message" not in indexes

        user_client_msg_index = await connection.scalar(
            text(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = current_schema()
                    AND indexname = 'uq_messages_user_client_message'
                """
            )
        )
        assert isinstance(user_client_msg_index, str)
        assert "UNIQUE INDEX" in user_client_msg_index
        assert "(user_id, client_message_id)" in user_client_msg_index
        assert "client_message_id IS NOT NULL" in user_client_msg_index

        active_turn_page_index = await connection.scalar(
            text(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = current_schema()
                    AND indexname = 'ix_turns_active_conversation_turn_no_desc'
                """
            )
        )
        assert isinstance(active_turn_page_index, str)
        assert "UNIQUE INDEX" not in active_turn_page_index
        assert "(user_id, conversation_id, turn_no DESC)" in active_turn_page_index
        assert "status = 'normal'" in active_turn_page_index
        assert "is_active = true" in active_turn_page_index

        user_email_index = await connection.scalar(
            text(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = current_schema()
                    AND indexname = 'uq_users_normal_email_ci'
                """
            )
        )
        assert isinstance(user_email_index, str)
        assert "UNIQUE INDEX" in user_email_index
        assert "lower((email)::text)" in user_email_index
        assert "email IS NOT NULL" in user_email_index
        assert "status = 'normal'" in user_email_index

        message_constraints = {
            str(name)
            for name in (
                await connection.scalars(
                    text(
                        """
                        SELECT conname
                        FROM pg_constraint
                        WHERE conrelid = 'messages'::regclass
                        """
                    )
                )
            ).all()
        }
        assert {
            "ck_messages_message_role_shape",
            "ck_messages_message_content_json_string",
            "ck_messages_message_tool_calls_json_array",
            "ck_messages_message_provider_state_json_object",
            "ck_messages_message_metadata_json_object",
            "uq_messages_conversation_sequence",
        } <= message_constraints

        turn_constraints = {
            str(name)
            for name in (
                await connection.scalars(
                    text(
                        """
                        SELECT conname
                        FROM pg_constraint
                        WHERE conrelid = 'turns'::regclass
                        """
                    )
                )
            ).all()
        }
        assert {
            "pk_turns",
            "ck_turns_turn_no_positive",
            "ck_turns_attempt_no_positive",
            "ck_turns_terminal_shape",
            "uq_turns_conversation_turn_no",
            "uq_turns_conversation_request_attempt",
        } <= turn_constraints


async def test_fix_phase1_migration_drops_all_fks_and_backfills_turns(
    database_url: str,
    database_engine: AsyncEngine,
) -> None:
    alembic_config = _alembic_config(database_url)
    started_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    finished_at = datetime(2026, 12, 1, 10, 1, tzinfo=UTC)

    try:
        await database_engine.dispose()
        await asyncio.to_thread(command.downgrade, alembic_config, PREVIOUS_REVISION)

        async with database_engine.begin() as conn:
            legacy_fk_count = await conn.scalar(
                text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")
            )
            assert legacy_fk_count == 4
            assert await conn.scalar(text("SELECT to_regclass('turns')")) is None

            user_id = await conn.scalar(
                text(
                    """
                    INSERT INTO users (email, display_name)
                    VALUES ('alice@example.com', 'Alice')
                    RETURNING id
                    """
                )
            )
            assert isinstance(user_id, int)

            # Conversation 1: Turn 1 completed with tool call; Turn 2 failed (user only).
            conv1_id = await conn.scalar(
                text(
                    """
                    INSERT INTO conversations (
                        user_id,
                        title,
                        agent_status,
                        last_error_code,
                        last_error_message,
                        agent_started_at,
                        agent_finished_at
                    )
                    VALUES (
                        :user_id,
                        'Conv 1',
                        'failed',
                        'provider_timeout',
                        'Upstream timed out.',
                        :started_at,
                        :finished_at
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "started_at": started_at,
                    "finished_at": finished_at,
                },
            )
            assert isinstance(conv1_id, int)

            c1_user1_id = await conn.scalar(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        client_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        1,
                        'user',
                        CAST('"Run echo tool"' AS jsonb),
                        :client_message_id
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv1_id,
                    "client_message_id": uuid4(),
                },
            )
            assert isinstance(c1_user1_id, int)

            await conn.execute(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        tool_calls,
                        request_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        2,
                        'assistant',
                        CAST('[{"id": "call_1", "name": "echo", "arguments": "{}"}]' AS jsonb),
                        :request_message_id
                    )
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv1_id,
                    "request_message_id": c1_user1_id,
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        tool_call_id,
                        request_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        3,
                        'tool',
                        CAST('"ok"' AS jsonb),
                        'call_1',
                        :request_message_id
                    )
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv1_id,
                    "request_message_id": c1_user1_id,
                },
            )
            c1_final_id = await conn.scalar(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        request_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        4,
                        'assistant',
                        CAST('"All done."' AS jsonb),
                        :request_message_id
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv1_id,
                    "request_message_id": c1_user1_id,
                },
            )
            assert isinstance(c1_final_id, int)

            c1_user2_id = await conn.scalar(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        client_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        5,
                        'user',
                        CAST('"Second turn failed"' AS jsonb),
                        :client_message_id
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv1_id,
                    "client_message_id": uuid4(),
                },
            )
            assert isinstance(c1_user2_id, int)

            # Conversation 2: Turn 1 incomplete (migrated_incomplete); Turn 2 running.
            conv2_id = await conn.scalar(
                text(
                    """
                    INSERT INTO conversations (
                        user_id,
                        title,
                        agent_status,
                        agent_started_at
                    )
                    VALUES (:user_id, 'Conv 2', 'running', :started_at)
                    RETURNING id
                    """
                ),
                {"user_id": user_id, "started_at": started_at},
            )
            assert isinstance(conv2_id, int)

            await conn.execute(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        client_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        1,
                        'user',
                        CAST('"Earlier incomplete turn"' AS jsonb),
                        :client_message_id
                    )
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv2_id,
                    "client_message_id": uuid4(),
                },
            )
            c2_user2_id = await conn.scalar(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        client_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        2,
                        'user',
                        CAST('"Currently running turn"' AS jsonb),
                        :client_message_id
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv2_id,
                    "client_message_id": uuid4(),
                },
            )
            assert isinstance(c2_user2_id, int)

            await conn.execute(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        tool_calls,
                        request_message_id
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        3,
                        'assistant',
                        CAST('[{"id": "call_2", "name": "echo", "arguments": "{}"}]' AS jsonb),
                        :request_message_id
                    )
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv2_id,
                    "request_message_id": c2_user2_id,
                },
            )

            # Conversation 3: Soft-deleted conversation preserves status='deleted'.
            conv3_id = await conn.scalar(
                text(
                    """
                    INSERT INTO conversations (user_id, title, agent_status, status)
                    VALUES (:user_id, 'Deleted Conv', 'idle', 'deleted')
                    RETURNING id
                    """
                ),
                {"user_id": user_id},
            )
            assert isinstance(conv3_id, int)

            c3_user1_id = await conn.scalar(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        client_message_id,
                        status
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        1,
                        'user',
                        CAST('"Deleted prompt"' AS jsonb),
                        :client_message_id,
                        'deleted'
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv3_id,
                    "client_message_id": uuid4(),
                },
            )
            assert isinstance(c3_user1_id, int)

            c3_final_id = await conn.scalar(
                text(
                    """
                    INSERT INTO messages (
                        user_id,
                        conversation_id,
                        sequence_no,
                        role,
                        content,
                        request_message_id,
                        status
                    )
                    VALUES (
                        :user_id,
                        :conversation_id,
                        2,
                        'assistant',
                        CAST('"Deleted answer"' AS jsonb),
                        :request_message_id,
                        'deleted'
                    )
                    RETURNING id
                    """
                ),
                {
                    "user_id": user_id,
                    "conversation_id": conv3_id,
                    "request_message_id": c3_user1_id,
                },
            )
            assert isinstance(c3_final_id, int)

        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")

        async with database_engine.connect() as conn:
            fk_count = await conn.scalar(
                text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")
            )
            assert fk_count == 0

            c1_turns = (
                await conn.execute(
                    text(
                        """
                        SELECT
                            id,
                            turn_no,
                            parent_turn_id,
                            request_message_id,
                            attempt_no,
                            is_active,
                            turn_status,
                            final_message_id,
                            provider,
                            model,
                            model_calls,
                            tool_calls,
                            error_code,
                            error_message,
                            finished_at,
                            status
                        FROM turns
                        WHERE conversation_id = :conversation_id
                        ORDER BY turn_no
                        """
                    ),
                    {"conversation_id": conv1_id},
                )
            ).mappings().all()
            assert len(c1_turns) == 2

            assert c1_turns[0]["turn_no"] == 1
            assert c1_turns[0]["parent_turn_id"] is None
            assert c1_turns[0]["request_message_id"] == c1_user1_id
            assert c1_turns[0]["attempt_no"] == 1
            assert c1_turns[0]["is_active"] is True
            assert c1_turns[0]["turn_status"] == "completed"
            assert c1_turns[0]["final_message_id"] == c1_final_id
            assert c1_turns[0]["provider"] == "unknown"
            assert c1_turns[0]["model"] == "unknown"
            assert c1_turns[0]["model_calls"] == 2
            assert c1_turns[0]["tool_calls"] == 1
            assert c1_turns[0]["error_code"] is None
            assert c1_turns[0]["error_message"] is None
            assert c1_turns[0]["finished_at"] is not None
            assert c1_turns[0]["status"] == "normal"

            assert c1_turns[1]["turn_no"] == 2
            assert c1_turns[1]["parent_turn_id"] == c1_turns[0]["id"]
            assert c1_turns[1]["request_message_id"] == c1_user2_id
            assert c1_turns[1]["attempt_no"] == 1
            assert c1_turns[1]["is_active"] is True
            assert c1_turns[1]["turn_status"] == "failed"
            assert c1_turns[1]["final_message_id"] is None
            assert c1_turns[1]["model_calls"] == 0
            assert c1_turns[1]["tool_calls"] == 0
            assert c1_turns[1]["error_code"] == "provider_timeout"
            assert c1_turns[1]["error_message"] == "Upstream timed out."
            assert c1_turns[1]["finished_at"] is not None
            assert c1_turns[1]["status"] == "normal"

            c2_turns = (
                await conn.execute(
                    text(
                        """
                        SELECT
                            id,
                            turn_no,
                            parent_turn_id,
                            turn_status,
                            final_message_id,
                            model_calls,
                            tool_calls,
                            error_code,
                            error_message,
                            finished_at
                        FROM turns
                        WHERE conversation_id = :conversation_id
                        ORDER BY turn_no
                        """
                    ),
                    {"conversation_id": conv2_id},
                )
            ).mappings().all()
            assert len(c2_turns) == 2
            assert c2_turns[0]["parent_turn_id"] is None
            assert c2_turns[0]["turn_status"] == "failed"
            assert c2_turns[0]["error_code"] == "migrated_incomplete"
            assert c2_turns[0]["error_message"] == "Historical turn did not complete."
            assert c2_turns[0]["finished_at"] is not None

            assert c2_turns[1]["parent_turn_id"] == c2_turns[0]["id"]
            assert c2_turns[1]["turn_status"] == "running"
            assert c2_turns[1]["final_message_id"] is None
            assert c2_turns[1]["model_calls"] == 1
            assert c2_turns[1]["tool_calls"] == 0
            assert c2_turns[1]["error_code"] is None
            assert c2_turns[1]["error_message"] is None
            assert c2_turns[1]["finished_at"] is None

            c3_turns = (
                await conn.execute(
                    text(
                        """
                        SELECT turn_no, parent_turn_id, turn_status, final_message_id, status
                        FROM turns
                        WHERE conversation_id = :conversation_id
                        ORDER BY turn_no
                        """
                    ),
                    {"conversation_id": conv3_id},
                )
            ).mappings().all()
            assert len(c3_turns) == 1
            assert c3_turns[0]["parent_turn_id"] is None
            assert c3_turns[0]["turn_status"] == "completed"
            assert c3_turns[0]["final_message_id"] == c3_final_id
            assert c3_turns[0]["status"] == "deleted"

            null_turn_msgs = await conn.scalar(
                text(
                    """
                    SELECT count(*)
                    FROM messages
                    WHERE role IN ('assistant', 'tool') AND turn_id IS NULL
                    """
                )
            )
            assert null_turn_msgs == 0
            user_with_turn = await conn.scalar(
                text("SELECT count(*) FROM messages WHERE role = 'user' AND turn_id IS NOT NULL")
            )
            assert user_with_turn == 0
            c1_linked_turn_ids = set(
                (
                    await conn.scalars(
                        text(
                            """
                            SELECT turn_id
                            FROM messages
                            WHERE conversation_id = :conversation_id
                              AND role IN ('assistant', 'tool')
                            """
                        ),
                        {"conversation_id": conv1_id},
                    )
                ).all()
            )
            assert c1_linked_turn_ids == {c1_turns[0]["id"]}

        # Verify full downgrade -> upgrade reversibility.
        await database_engine.dispose()
        await asyncio.to_thread(command.downgrade, alembic_config, PREVIOUS_REVISION)

        async with database_engine.connect() as conn:
            restored_fk_count = await conn.scalar(
                text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")
            )
            assert restored_fk_count == 4
            assert await conn.scalar(text("SELECT to_regclass('turns')")) is None
            turn_enum_count = await conn.scalar(
                text("SELECT count(*) FROM pg_type WHERE typname = 'turn_status'")
            )
            assert turn_enum_count == 0

        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")

        async with database_engine.connect() as conn:
            assert (
                await conn.scalar(text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'"))
                == 0
            )
            assert await conn.scalar(text("SELECT count(*) FROM turns")) == 5
            assert (
                await conn.scalar(
                    text(
                        """
                        SELECT count(*)
                        FROM messages
                        WHERE role IN ('assistant', 'tool') AND turn_id IS NULL
                        """
                    )
                )
                == 0
            )
    finally:
        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")
        async with database_engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE turns, messages, conversations, users RESTART IDENTITY CASCADE")
            )


async def test_f8_indexes_migration_downgrade_and_upgrade_is_reversible(
    database_url: str,
    database_engine: AsyncEngine,
) -> None:
    alembic_config = _alembic_config(database_url)

    async def _fetch_index_names() -> set[str]:
        async with database_engine.connect() as conn:
            return {
                str(name)
                for name in (
                    await conn.scalars(
                        text(
                            """
                            SELECT indexname
                            FROM pg_indexes
                            WHERE schemaname = current_schema()
                                AND tablename IN ('messages', 'turns')
                            """
                        )
                    )
                ).all()
            }

    async def _fk_count() -> int:
        async with database_engine.connect() as conn:
            count = await conn.scalar(
                text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")
            )
            return int(count or 0)

    try:
        head_indexes = await _fetch_index_names()
        assert "uq_messages_user_client_message" in head_indexes
        assert "ix_turns_active_conversation_turn_no_desc" in head_indexes
        assert "uq_messages_user_conversation_client_message" not in head_indexes
        assert await _fk_count() == 0

        await database_engine.dispose()
        await asyncio.to_thread(command.downgrade, alembic_config, TURNS_REVISION)

        downgraded_indexes = await _fetch_index_names()
        assert "uq_messages_user_conversation_client_message" in downgraded_indexes
        assert "uq_messages_user_client_message" not in downgraded_indexes
        assert "ix_turns_active_conversation_turn_no_desc" not in downgraded_indexes
        assert await _fk_count() == 0

        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")

        reupgraded_indexes = await _fetch_index_names()
        assert "uq_messages_user_client_message" in reupgraded_indexes
        assert "ix_turns_active_conversation_turn_no_desc" in reupgraded_indexes
        assert "uq_messages_user_conversation_client_message" not in reupgraded_indexes
        assert await _fk_count() == 0
    finally:
        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")


async def test_f10_backend_hardening_migration_reversible_and_offline_sql_works(
    database_url: str,
    database_engine: AsyncEngine,
) -> None:
    alembic_config = _alembic_config(database_url)
    # Offline SQL generation across the full migration chain must succeed (0002 + 0005).
    await asyncio.to_thread(command.upgrade, alembic_config, "head", True)

    try:
        await database_engine.dispose()
        await asyncio.to_thread(command.downgrade, alembic_config, F8_REVISION)
        async with database_engine.connect() as conn:
            cols = {
                str(name)
                for name in (
                    await conn.scalars(
                        text(
                            """
                            SELECT column_name
                            FROM information_schema.columns
                            WHERE table_schema = current_schema() AND table_name = 'turns'
                            """
                        )
                    )
                ).all()
            }
            assert "lease_owner" not in cols
            assert "lease_expires_at" not in cols

        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")
        async with database_engine.connect() as conn:
            cols = {
                str(name)
                for name in (
                    await conn.scalars(
                        text(
                            """
                            SELECT column_name
                            FROM information_schema.columns
                            WHERE table_schema = current_schema() AND table_name = 'turns'
                            """
                        )
                    )
                ).all()
            }
            assert "lease_owner" in cols
            assert "lease_expires_at" in cols
    finally:
        await database_engine.dispose()
        await asyncio.to_thread(command.upgrade, alembic_config, "head")
