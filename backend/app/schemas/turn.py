"""Public Turn, embedded Turn message, and batch step message schemas."""

from __future__ import annotations

from typing import Literal, Self

from backend.app.agent import MessageRole, PersistedToolCall, TurnStatus
from backend.app.db import MessageRecord
from backend.app.schemas.common import (
    ApiModel,
    CursorPageResponse,
    EntityId,
    ResourceError,
    SequenceNumber,
    UtcDatetime,
)
from backend.app.schemas.conversation import ConversationResponse
from backend.app.schemas.sse import TurnUsageResponse
from pydantic import Field, model_validator


class TurnError(ResourceError):
    """Stable sanitized turn error."""


class TurnUserMessageResponse(ApiModel):
    id: EntityId
    sequence_no: SequenceNumber
    role: Literal["user"] = "user"
    content: str
    created_at: UtcDatetime

    @classmethod
    def from_record(cls, record: MessageRecord) -> Self:
        if record.role is not MessageRole.USER or record.content is None:
            raise ValueError("TurnUserMessageResponse requires a user message with content")
        return cls(
            id=str(record.id),
            sequence_no=str(record.sequence_no),
            role="user",
            content=record.content,
            created_at=record.created_at,
        )


class TurnStepMessageResponse(ApiModel):
    id: EntityId
    turn_id: EntityId
    sequence_no: SequenceNumber
    role: Literal["assistant", "tool"]
    content: str | None
    tool_calls: tuple[PersistedToolCall, ...] | None = None
    tool_call_id: str | None = None
    created_at: UtcDatetime

    @model_validator(mode="after")
    def validate_role_fields(self) -> Self:
        if self.role == "assistant":
            if self.tool_call_id is not None:
                raise ValueError("assistant messages cannot have tool_call_id")
            if self.content is None and not self.tool_calls:
                raise ValueError("assistant messages require content or tool_calls")
        else:
            if (
                self.tool_call_id is None
                or self.content is None
                or self.tool_calls is not None
            ):
                raise ValueError(
                    "tool messages require content and tool_call_id and cannot have tool_calls"
                )
        return self

    @classmethod
    def from_record(cls, record: MessageRecord) -> Self:
        if record.turn_id is None:
            raise ValueError("TurnStepMessageResponse requires turn_id")
        if record.role is MessageRole.ASSISTANT:
            role: Literal["assistant", "tool"] = "assistant"
        elif record.role is MessageRole.TOOL:
            role = "tool"
        else:
            raise ValueError("TurnStepMessageResponse cannot wrap a user message")
        return cls(
            id=str(record.id),
            turn_id=str(record.turn_id),
            sequence_no=str(record.sequence_no),
            role=role,
            content=record.content,
            tool_calls=record.tool_calls,
            tool_call_id=record.tool_call_id,
            created_at=record.created_at,
        )


class TurnResponse(ApiModel):
    id: EntityId
    conversation_id: EntityId
    turn_no: SequenceNumber
    parent_turn_id: EntityId | None
    request_message_id: EntityId
    attempt_no: int = Field(gt=0)
    is_active: bool
    turn_status: TurnStatus
    final_message_id: EntityId | None
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    model_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    usage: TurnUsageResponse | None
    error: TurnError | None
    events_url: str = Field(min_length=1)
    started_at: UtcDatetime
    first_token_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    user_message: TurnUserMessageResponse
    final_message: TurnStepMessageResponse | None

    @model_validator(mode="after")
    def validate_final_message(self) -> Self:
        if self.final_message is not None:
            if self.final_message.role != "assistant":
                raise ValueError("final_message must be an assistant message")
            if self.final_message.tool_calls is not None:
                raise ValueError("final_message cannot contain tool_calls")
            if self.final_message.turn_id != self.id:
                raise ValueError("final_message.turn_id must match turn.id")
        return self


class TurnListResponse(CursorPageResponse[TurnResponse]):
    """Cursor-paginated active turns list plus current running turn pointer."""

    active_turn_id: EntityId | None


class TurnSubmissionResponse(ApiModel):
    conversation: ConversationResponse
    turn: TurnResponse


class TurnMessagesResponse(ApiModel):
    items: tuple[TurnStepMessageResponse, ...]


__all__ = [
    "TurnError",
    "TurnListResponse",
    "TurnMessagesResponse",
    "TurnResponse",
    "TurnStepMessageResponse",
    "TurnSubmissionResponse",
    "TurnUsageResponse",
    "TurnUserMessageResponse",
]
