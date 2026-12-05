"""Public Turn and Token Usage response schemas."""

from __future__ import annotations

from backend.app.agent import TurnStatus
from backend.app.schemas.common import ApiModel, EntityId, SequenceNumber, UtcDatetime
from backend.app.schemas.sse import TurnUsageResponse
from pydantic import Field


class TurnError(ApiModel):
    code: str
    message: str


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
    started_at: UtcDatetime
    first_token_at: UtcDatetime | None
    finished_at: UtcDatetime | None


class TurnListResponse(ApiModel):
    items: tuple[TurnResponse, ...]
    total_usage: TurnUsageResponse | None


__all__ = [
    "TurnError",
    "TurnListResponse",
    "TurnResponse",
    "TurnUsageResponse",
]
