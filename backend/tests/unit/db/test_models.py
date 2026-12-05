"""Static model and command contracts for Phase 1 / fix-phase1 DB schema."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from backend.app.agent import AgentStatus, MessageRole, TurnStatus, TurnUsage
from backend.app.db import (
    Base,
    Conversation,
    ConversationRecord,
    ConversationWithActiveTurn,
    CreateAssistantMessage,
    CreateUserMessage,
    Message,
    RecordStatus,
    User,
)
from backend.app.db.entities import CreateToolMessage, CreateTurn, TurnRecord, UnmatchedToolCall
from backend.app.db.models import Turn
from backend.app.db.repositories.mappers import to_message_record, to_turn_record
from pydantic import ValidationError
from sqlalchemy import BigInteger, Identity, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import configure_mappers


def _make_turn_record(
    *,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    total_tokens: int | None = None,
) -> TurnRecord:
    now = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    return TurnRecord(
        id=1,
        user_id=10,
        conversation_id=20,
        turn_no=1,
        parent_turn_id=None,
        request_message_id=30,
        attempt_no=1,
        is_active=True,
        final_message_id=None,
        turn_status=TurnStatus.RUNNING,
        provider="openai",
        model="gpt-4o-mini",
        started_at=now,
        first_token_at=None,
        finished_at=None,
        model_calls=0,
        tool_calls=0,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        error_code=None,
        error_message=None,
        status=RecordStatus.NORMAL,
        created_at=now,
        updated_at=now,
    )


def test_all_models_use_bigint_always_identity_and_audit_columns() -> None:
    for model in (User, Conversation, Message, Turn):
        table = model.__table__
        assert isinstance(table.c.id.type, BigInteger)
        assert isinstance(table.c.id.server_default, Identity)
        assert table.c.id.server_default.always is True
        assert {"status", "created_at", "updated_at"} <= set(table.c.keys())
        assert table.c.status.default is None
        assert table.c.status.server_default is not None


def test_message_model_uses_postgresql_jsonb_and_frozen_indexes() -> None:
    table = Message.__table__
    assert isinstance(table.c.content.type, JSONB)
    assert isinstance(table.c.tool_calls.type, JSONB)
    assert isinstance(table.c.provider_state.type, JSONB)
    assert isinstance(table.c.metadata.type, JSONB)
    assert isinstance(table.c.turn_id.type, BigInteger)
    assert table.c.turn_id.nullable is True

    index_names = {index.name for index in table.indexes}
    assert index_names == {
        "ix_messages_user_conversation_request_sequence",
        "ix_messages_user_conversation_status_sequence",
        "ix_messages_user_conversation_turn_sequence",
        "uq_messages_turn_tool_call",
        "uq_messages_user_client_message",
    }
    assert "uq_messages_user_conversation_client_message" not in index_names

    client_msg_index = next(
        index for index in table.indexes if index.name == "uq_messages_user_client_message"
    )
    assert client_msg_index.unique is True
    assert [col.name for col in client_msg_index.columns] == ["user_id", "client_message_id"]
    where_clause = client_msg_index.dialect_options["postgresql"]["where"]
    assert str(where_clause) == "client_message_id IS NOT NULL"


def test_turn_model_uses_frozen_indexes_and_constraints() -> None:
    table = Turn.__table__
    index_names = {index.name for index in table.indexes}
    assert index_names == {
        "uq_turns_active_request_message",
        "uq_turns_conversation_running",
        "ix_turns_active_conversation_turn_no_desc",
        "ix_turns_user_conversation_status_turn_no_desc",
        "ix_turns_user_conversation_active_parent",
        "ix_turns_analytics_created_status_model",
        "ix_turns_running_lease_expires",
    }
    active_page_index = next(
        index for index in table.indexes if index.name == "ix_turns_active_conversation_turn_no_desc"
    )
    assert active_page_index.unique is False
    active_page_where = active_page_index.dialect_options["postgresql"]["where"]
    assert str(active_page_where) == "status = 'normal' AND is_active = TRUE"
    constraint_names = {constraint.name for constraint in table.constraints}
    assert {
        "pk_turns",
        "ck_turns_turn_no_positive",
        "ck_turns_attempt_no_positive",
        "ck_turns_terminal_shape",
        "ck_turns_counters_non_negative",
        "uq_turns_conversation_turn_no",
        "uq_turns_conversation_request_attempt",
    } <= constraint_names
    assert "uq_users_normal_email_ci" in {index.name for index in User.__table__.indexes}
    assert "ix_conversations_running_user" in {
        index.name for index in Conversation.__table__.indexes
    }
    assert "ck_messages_sequence_no_positive" in {
        constraint.name for constraint in Message.__table__.constraints
    }


def test_user_password_hash_is_nullable_and_eagerly_mapped() -> None:
    column = User.__table__.c.password_hash

    assert isinstance(column.type, String)
    assert column.type.length == 512
    assert column.nullable
    assert not User.password_hash.property.deferred
    assert not User.password_hash.property.raiseload


def test_metadata_registers_only_phase1_business_tables() -> None:
    assert set(Base.metadata.tables) == {"users", "conversations", "messages", "turns"}


def test_sqlalchemy_metadata_contains_zero_foreign_keys() -> None:
    configure_mappers()
    foreign_keys = [fk for table in Base.metadata.tables.values() for fk in table.foreign_keys]
    assert foreign_keys == []
    assert "turns" in Base.metadata.tables
    assert "turn_id" in Base.metadata.tables["messages"].c


def test_database_commands_validate_message_shapes() -> None:
    user = CreateUserMessage(
        sequence_no=1,
        content="hello",
        client_message_id=uuid4(),
    )
    assert user.metadata == {}

    with pytest.raises(ValidationError):
        CreateAssistantMessage(
            sequence_no=2,
            request_message_id=1,
            turn_id=1,
        )

    tool = CreateToolMessage(
        sequence_no=3,
        request_message_id=1,
        turn_id=1,
        tool_call_id="call_1",
        content="ok",
    )
    assert tool.turn_id == 1

    turn_cmd = CreateTurn(
        turn_no=1,
        parent_turn_id=None,
        request_message_id=1,
        provider="openai",
        model="gpt-4o-mini",
    )
    assert turn_cmd.attempt_no == 1
    assert turn_cmd.is_active is True

    with pytest.raises(ValidationError):
        UnmatchedToolCall(
            assistant_message_id=1,
            request_message_id=1,
            turn_id=0,
            assistant_sequence_no=2,
            tool_call_index=0,
            tool_call={
                "id": "call_1",
                "type": "function",
                "function": {"name": "echo", "arguments": "{}"},
            },
        )


def test_turn_record_usage_property_returns_none_only_when_all_null() -> None:
    record = _make_turn_record(input_tokens=None, output_tokens=None, total_tokens=None)
    assert record.usage is None
    partial = _make_turn_record(input_tokens=10, output_tokens=None, total_tokens=None)
    assert partial.usage == TurnUsage(input_tokens=10, output_tokens=0, total_tokens=0)
    with_usage = _make_turn_record(input_tokens=10, output_tokens=5, total_tokens=15)
    assert with_usage.usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)


def test_mappers_map_turn_record_and_message_turn_id() -> None:
    now = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    turn_model = Turn(
        id=7,
        user_id=10,
        conversation_id=20,
        turn_no=1,
        parent_turn_id=None,
        request_message_id=30,
        attempt_no=1,
        is_active=True,
        final_message_id=None,
        turn_status=TurnStatus.RUNNING,
        provider="openai",
        model="gpt-4o-mini",
        started_at=now,
        first_token_at=None,
        finished_at=None,
        model_calls=1,
        tool_calls=0,
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
        error_code=None,
        error_message=None,
        status=RecordStatus.NORMAL,
        created_at=now,
        updated_at=now,
    )
    turn_record = to_turn_record(turn_model)
    assert turn_record.id == 7
    assert turn_record.usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)

    msg_model = Message(
        id=31,
        user_id=10,
        conversation_id=20,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="hi",
        tool_calls=None,
        tool_call_id=None,
        request_message_id=30,
        turn_id=7,
        client_message_id=None,
        provider_state=None,
        message_metadata={},
        status=RecordStatus.NORMAL,
        created_at=now,
        updated_at=now,
    )
    msg_record = to_message_record(msg_model)
    assert msg_record.turn_id == 7


def test_public_enums_match_frozen_values() -> None:
    assert [item.value for item in RecordStatus] == ["normal", "deleted"]
    assert [item.value for item in MessageRole] == ["user", "assistant", "tool"]
    assert [item.value for item in TurnStatus] == ["running", "completed", "failed"]


def test_conversation_with_active_turn_entity_validation() -> None:
    now = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    conversation = ConversationRecord(
        id=1,
        user_id=10,
        title="Hello",
        agent_status=AgentStatus.RUNNING,
        last_error_code=None,
        last_error_message=None,
        agent_started_at=now,
        agent_finished_at=None,
        status=RecordStatus.NORMAL,
        created_at=now,
        updated_at=now,
    )
    wrapped = ConversationWithActiveTurn(conversation=conversation, active_turn_id=42)
    assert wrapped.active_turn_id == 42

    idle_wrapped = ConversationWithActiveTurn(conversation=conversation, active_turn_id=None)
    assert idle_wrapped.active_turn_id is None

    with pytest.raises(ValidationError):
        ConversationWithActiveTurn(conversation=conversation, active_turn_id=0)
