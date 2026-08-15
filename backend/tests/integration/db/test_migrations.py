"""Catalog-level verification of the real PostgreSQL migration."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.asyncio


async def test_single_head_and_expected_native_schema(database_engine: AsyncEngine) -> None:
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
                        'message_role'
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
            "user_role": ("user", "admin"),
        }

        columns = (
            await connection.execute(
                text(
                    """
                    SELECT table_name, column_name, data_type, is_identity, identity_generation
                    FROM information_schema.columns
                    WHERE table_schema = current_schema()
                        AND table_name IN ('users', 'conversations', 'messages')
                    """
                )
            )
        ).mappings()
        by_column = {(str(row["table_name"]), str(row["column_name"])): row for row in columns}
        for table_name in ("users", "conversations", "messages"):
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
        password_hash = by_column[("users", "password_hash")]
        assert password_hash["data_type"] == "character varying"


async def test_required_indexes_and_constraints_exist(database_engine: AsyncEngine) -> None:
    async with database_engine.connect() as connection:
        indexes = {
            str(name)
            for name in (
                await connection.scalars(
                    text(
                        """
                        SELECT indexname
                        FROM pg_indexes
                        WHERE schemaname = current_schema()
                            AND tablename IN ('users', 'conversations', 'messages')
                        """
                    )
                )
            ).all()
        }
        assert {
            "ix_conversations_user_status_updated_desc",
            "ix_messages_user_conversation_status_sequence",
            "ix_messages_user_conversation_request_sequence",
            "uq_messages_user_conversation_client_message",
            "uq_messages_conversation_tool_call",
            "uq_users_normal_email_ci",
        } <= indexes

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

        constraints = {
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
        } <= constraints
