"""Conversation request and response schemas."""

from __future__ import annotations

from typing import Self
from uuid import UUID

from backend.app.agent import AgentStatus
from backend.app.db import ConversationRecord, RecordStatus
from backend.app.schemas.common import (
    MAX_CONVERSATION_TITLE_LENGTH,
    ApiModel,
    CursorPageResponse,
    EntityId,
    ResourceError,
    UtcDatetime,
)
from pydantic import Field, field_validator, model_validator


class ConversationSubmitRequest(ApiModel):
    """Unified submit payload: create conversation+first turn or append turn."""

    conversation_id: EntityId | None = None
    content: str
    client_message_id: UUID
    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CONVERSATION_TITLE_LENGTH,
    )

    @field_validator("content")
    @classmethod
    def require_visible_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value

    @field_validator("title", mode="before")
    @classmethod
    def clean_optional_title(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("title must be a string")
        return value.strip()

    @model_validator(mode="after")
    def forbid_title_for_existing_conversation(self) -> Self:
        if self.conversation_id is not None and self.title is not None:
            raise ValueError("title cannot be specified when conversation_id is provided")
        return self


class ConversationUpdate(ApiModel):
    title: str = Field(min_length=1, max_length=MAX_CONVERSATION_TITLE_LENGTH)

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a string")
        return value.strip()


class ConversationError(ResourceError):
    """Stable sanitized conversation error."""


class ConversationSummary(ApiModel):
    id: EntityId
    title: str
    status: RecordStatus
    agent_status: AgentStatus
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @classmethod
    def from_record(cls, record: ConversationRecord) -> Self:
        return cls(
            id=str(record.id),
            title=record.title,
            status=record.status,
            agent_status=record.agent_status,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class ConversationResponse(ConversationSummary):
    active_turn_id: EntityId | None
    last_error: ConversationError | None

    @classmethod
    def from_record(
        cls,
        record: ConversationRecord,
        *,
        active_turn_id: int | None = None,
    ) -> Self:
        last_error = (
            ConversationError(
                code=record.last_error_code,
                message=record.last_error_message,
            )
            if record.last_error_code is not None and record.last_error_message is not None
            else None
        )
        return cls(
            id=str(record.id),
            title=record.title,
            status=record.status,
            agent_status=record.agent_status,
            active_turn_id=str(active_turn_id) if active_turn_id is not None else None,
            last_error=last_error,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class ConversationListResponse(CursorPageResponse[ConversationSummary]):
    """Cursor-paginated conversation list."""
