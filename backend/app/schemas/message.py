"""Message request and response schemas."""

from __future__ import annotations

from typing import Self
from uuid import UUID

from backend.app.agent import MessageRole, PersistedToolCall
from backend.app.db import MessageRecord
from backend.app.schemas.common import ApiModel, EntityId, SequenceNumber, UtcDatetime
from backend.app.schemas.conversation import ConversationResponse
from backend.app.schemas.turn import TurnResponse
from pydantic import field_validator


class MessageCreate(ApiModel):
    content: str
    client_message_id: UUID

    @field_validator("content")
    @classmethod
    def require_visible_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class MessageResponse(ApiModel):
    id: EntityId
    conversation_id: EntityId
    sequence_no: SequenceNumber
    role: MessageRole
    content: str | None
    tool_calls: tuple[PersistedToolCall, ...] | None
    tool_call_id: str | None
    request_message_id: EntityId | None
    turn_id: EntityId | None
    created_at: UtcDatetime

    @classmethod
    def from_record(
        cls,
        record: MessageRecord,
        *,
        turn_id: int | None = None,
    ) -> Self:
        return cls(
            id=str(record.id),
            conversation_id=str(record.conversation_id),
            sequence_no=str(record.sequence_no),
            role=record.role,
            content=record.content,
            tool_calls=record.tool_calls,
            tool_call_id=record.tool_call_id,
            request_message_id=(
                str(record.request_message_id)
                if record.request_message_id is not None
                else None
            ),
            turn_id=str(turn_id) if turn_id is not None else None,
            created_at=record.created_at,
        )


class MessageListResponse(ApiModel):
    items: tuple[MessageResponse, ...]
    next_cursor: str | None


class MessageSubmissionResponse(ApiModel):
    conversation: ConversationResponse
    user_message: MessageResponse
    turn: TurnResponse
