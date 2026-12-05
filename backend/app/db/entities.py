"""Typed database-layer records, commands, and cursors."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from backend.app.agent import (
    AgentStatus,
    MessageRole,
    PersistedToolCall,
    ProviderState,
    TurnStatus,
    TurnUsage,
)
from backend.app.db.base import RecordStatus, UserRole
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, model_validator


class DatabaseModel(BaseModel):
    """Strict immutable value crossing the Repository boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class UserRecord(DatabaseModel):
    id: int = Field(gt=0)
    email: str | None
    display_name: str
    role: UserRole
    status: RecordStatus
    created_at: datetime
    updated_at: datetime
    password_hash: SecretStr | None = None


class EmailUnavailable(Exception):
    """A normal User already owns the requested email identifier."""


class ConversationRecord(DatabaseModel):
    id: int = Field(gt=0)
    user_id: int = Field(gt=0)
    title: str
    agent_status: AgentStatus
    last_error_code: str | None
    last_error_message: str | None
    agent_started_at: datetime | None
    agent_finished_at: datetime | None
    status: RecordStatus
    created_at: datetime
    updated_at: datetime


class ConversationWithActiveTurn(DatabaseModel):
    conversation: ConversationRecord
    active_turn_id: int | None = Field(default=None, gt=0)


class TurnRecord(DatabaseModel):
    id: int = Field(gt=0)
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    turn_no: int = Field(gt=0)
    parent_turn_id: int | None = Field(default=None, gt=0)
    request_message_id: int = Field(gt=0)
    attempt_no: int = Field(gt=0)
    is_active: bool
    final_message_id: int | None = Field(default=None, gt=0)
    turn_status: TurnStatus
    provider: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    started_at: datetime
    first_token_at: datetime | None = None
    finished_at: datetime | None = None
    model_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    error_code: str | None = None
    error_message: str | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    status: RecordStatus
    created_at: datetime
    updated_at: datetime

    @property
    def usage(self) -> TurnUsage | None:
        if (
            self.input_tokens is None
            and self.output_tokens is None
            and self.total_tokens is None
        ):
            return None
        return TurnUsage(
            input_tokens=0 if self.input_tokens is None else self.input_tokens,
            output_tokens=0 if self.output_tokens is None else self.output_tokens,
            total_tokens=0 if self.total_tokens is None else self.total_tokens,
        )


class MessageRecord(DatabaseModel):
    id: int = Field(gt=0)
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    sequence_no: int = Field(gt=0)
    role: MessageRole
    content: str | None
    tool_calls: tuple[PersistedToolCall, ...] | None
    tool_call_id: str | None
    request_message_id: int | None = Field(default=None, gt=0)
    turn_id: int | None = Field(default=None, gt=0)
    client_message_id: UUID | None
    provider_state: ProviderState | None
    metadata: dict[str, JsonValue]
    status: RecordStatus
    created_at: datetime
    updated_at: datetime


class ConversationCursor(DatabaseModel):
    """Stable descending conversation-list position."""

    updated_at: datetime
    id: int = Field(gt=0)


class CreateConversation(DatabaseModel):
    title: str = Field(min_length=1, max_length=500)


class CreateTurn(DatabaseModel):
    turn_no: int = Field(gt=0)
    parent_turn_id: int | None = Field(default=None, gt=0)
    request_message_id: int = Field(gt=0)
    attempt_no: int = Field(default=1, gt=0)
    is_active: bool = True
    provider: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    lease_owner: str | None = Field(default=None, min_length=1, max_length=128)
    lease_ttl_seconds: float | None = Field(default=None, gt=0, le=600)


class CreateUserMessage(DatabaseModel):
    sequence_no: int = Field(gt=0)
    content: str = Field(min_length=1)
    client_message_id: UUID
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class CreateAssistantMessage(DatabaseModel):
    sequence_no: int = Field(gt=0)
    request_message_id: int = Field(gt=0)
    turn_id: int = Field(gt=0)
    content: str | None = None
    tool_calls: tuple[PersistedToolCall, ...] | None = None
    provider_state: ProviderState | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_content_or_tool_calls(self) -> CreateAssistantMessage:
        if self.content is None and not self.tool_calls:
            raise ValueError("assistant messages require content or tool_calls")
        return self


class CreateToolMessage(DatabaseModel):
    sequence_no: int = Field(gt=0)
    request_message_id: int = Field(gt=0)
    turn_id: int = Field(gt=0)
    tool_call_id: str = Field(min_length=1, max_length=200)
    content: str
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class UnmatchedToolCall(DatabaseModel):
    assistant_message_id: int = Field(gt=0)
    request_message_id: int = Field(gt=0)
    turn_id: int = Field(gt=0)
    assistant_sequence_no: int = Field(gt=0)
    tool_call_index: int = Field(ge=0)
    tool_call: PersistedToolCall
