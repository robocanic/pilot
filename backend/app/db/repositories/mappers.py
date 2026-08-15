"""ORM-to-value mapping kept inside the database adapter."""

from backend.app.agent import PersistedToolCall, ProviderState
from backend.app.db.entities import ConversationRecord, MessageRecord, UserRecord
from backend.app.db.models import Conversation, Message, User
from pydantic import SecretStr


def to_user_record(model: User) -> UserRecord:
    return UserRecord(
        id=model.id,
        email=model.email,
        display_name=model.display_name,
        role=model.role,
        status=model.status,
        created_at=model.created_at,
        updated_at=model.updated_at,
        password_hash=(SecretStr(model.password_hash) if model.password_hash is not None else None),
    )


def to_conversation_record(model: Conversation) -> ConversationRecord:
    return ConversationRecord(
        id=model.id,
        user_id=model.user_id,
        title=model.title,
        agent_status=model.agent_status,
        last_error_code=model.last_error_code,
        last_error_message=model.last_error_message,
        agent_started_at=model.agent_started_at,
        agent_finished_at=model.agent_finished_at,
        status=model.status,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def to_message_record(model: Message) -> MessageRecord:
    tool_calls = (
        tuple(PersistedToolCall.model_validate(item) for item in model.tool_calls)
        if model.tool_calls is not None
        else None
    )
    provider_state = (
        ProviderState.model_validate(model.provider_state)
        if model.provider_state is not None
        else None
    )
    return MessageRecord(
        id=model.id,
        user_id=model.user_id,
        conversation_id=model.conversation_id,
        sequence_no=model.sequence_no,
        role=model.role,
        content=model.content,
        tool_calls=tool_calls,
        tool_call_id=model.tool_call_id,
        request_message_id=model.request_message_id,
        client_message_id=model.client_message_id,
        provider_state=provider_state,
        metadata=model.message_metadata,
        status=model.status,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )
