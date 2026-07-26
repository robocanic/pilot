"""Conversation request and response schemas."""

from __future__ import annotations

from typing import Self

from backend.app.agent import AgentStatus
from backend.app.db import ConversationRecord, RecordStatus
from backend.app.schemas.common import (
    DEFAULT_CONVERSATION_TITLE,
    MAX_CONVERSATION_TITLE_LENGTH,
    ApiModel,
    EntityId,
    UtcDatetime,
)
from pydantic import Field, field_validator


class ConversationCreate(ApiModel):
    title: str = Field(
        default=DEFAULT_CONVERSATION_TITLE,
        min_length=1,
        max_length=MAX_CONVERSATION_TITLE_LENGTH,
    )

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a string")
        return value.strip()


class ConversationUpdate(ApiModel):
    title: str = Field(min_length=1, max_length=MAX_CONVERSATION_TITLE_LENGTH)

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a string")
        return value.strip()


class ConversationError(ApiModel):
    code: str
    message: str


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
    events_url: str
    last_error: ConversationError | None

    @classmethod
    def from_record(cls, record: ConversationRecord) -> Self:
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
            events_url=f"/api/v1/conversations/{record.id}/events",
            last_error=last_error,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class ConversationListResponse(ApiModel):
    items: tuple[ConversationSummary, ...]
    next_cursor: str | None
