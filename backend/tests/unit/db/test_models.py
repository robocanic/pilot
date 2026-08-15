"""Static model and command contracts for Plan 03."""

from uuid import uuid4

import pytest
from backend.app.agent import MessageRole
from backend.app.db import (
    Base,
    Conversation,
    CreateAssistantMessage,
    CreateUserMessage,
    Message,
    RecordStatus,
    User,
)
from pydantic import ValidationError
from sqlalchemy import BigInteger, Identity, String
from sqlalchemy.dialects.postgresql import JSONB


def test_all_models_use_bigint_always_identity_and_audit_columns() -> None:
    for model in (User, Conversation, Message):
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

    index_names = {index.name for index in table.indexes}
    assert index_names == {
        "ix_messages_user_conversation_request_sequence",
        "ix_messages_user_conversation_status_sequence",
        "uq_messages_conversation_tool_call",
        "uq_messages_user_conversation_client_message",
    }


def test_user_password_hash_is_nullable_and_eagerly_mapped() -> None:
    column = User.__table__.c.password_hash

    assert isinstance(column.type, String)
    assert column.type.length == 512
    assert column.nullable
    assert not User.password_hash.property.deferred
    assert not User.password_hash.property.raiseload


def test_metadata_registers_only_phase1_business_tables() -> None:
    assert set(Base.metadata.tables) == {"users", "conversations", "messages"}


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
        )


def test_public_enums_match_frozen_values() -> None:
    assert [item.value for item in RecordStatus] == ["normal", "deleted"]
    assert [item.value for item in MessageRole] == ["user", "assistant", "tool"]
