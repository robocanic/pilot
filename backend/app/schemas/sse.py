"""Public Phase 1 / F8 SSE schemas."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal, Self

from backend.app.schemas.primitives import (
    ApiModel,
    EntityId,
    SequenceNumber,
    UtcDatetime,
)
from pydantic import (
    Field,
    RootModel,
    model_validator,
)

if TYPE_CHECKING:
    from backend.app.agent.models import TurnUsage

SseUtcDatetime = UtcDatetime


class FrozenSchema(ApiModel):
    """Immutable schema with strict unknown-field rejection."""


class ChatCompletionObject(StrEnum):
    CHUNK = "chat.completion.chunk"


class FinishReason(StrEnum):
    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CONTENT_FILTER = "content_filter"


class ToolCallType(StrEnum):
    FUNCTION = "function"


class ChunkToolFunction(FrozenSchema):
    name: str | None = None
    arguments: str | None = None


class ChunkToolCall(FrozenSchema):
    index: int = Field(ge=0)
    id: str | None = None
    type: ToolCallType | None = None
    function: ChunkToolFunction | None = None


class ChatCompletionDelta(FrozenSchema):
    role: Literal["assistant"] | None = None
    content: str | None = None
    tool_calls: tuple[ChunkToolCall, ...] | None = None


class ChatCompletionChoice(FrozenSchema):
    index: Literal[0] = 0
    delta: ChatCompletionDelta
    finish_reason: FinishReason | None = None


class OpenAIChatCompletionChunk(FrozenSchema):
    id: str = Field(min_length=1)
    object: Literal[ChatCompletionObject.CHUNK] = ChatCompletionObject.CHUNK
    created: int = Field(ge=0)
    model: str = Field(min_length=1)
    choices: tuple[ChatCompletionChoice, ...] = Field(min_length=1, max_length=1)


class AgentEventType(StrEnum):
    LOOP_STARTED = "agent.loop.started"
    MESSAGE_PERSISTED = "agent.message.persisted"
    TOOL_STARTED = "agent.tool.started"
    TOOL_COMPLETED = "agent.tool.completed"
    TOOL_FAILED = "agent.tool.failed"
    LOOP_COMPLETED = "agent.loop.completed"
    LOOP_FAILED = "agent.loop.failed"
    STREAM_RESET = "agent.stream.reset"


class StreamResetReason(StrEnum):
    CURSOR_EXPIRED = "cursor_expired"
    STREAM_MISSING = "stream_missing"
    TERMINAL_STREAM_MISSING = "terminal_stream_missing"
    CORRUPT_EVENT = "corrupt_event"


class LoopStartedData(FrozenSchema):
    provider: str
    model: str


class PublicToolCallFunction(FrozenSchema):
    name: str = Field(min_length=1)
    arguments: str


class PublicToolCall(FrozenSchema):
    id: str = Field(min_length=1)
    type: Literal["function"] = "function"
    function: PublicToolCallFunction


class TurnUsageResponse(FrozenSchema):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)

    @classmethod
    def from_domain(cls, usage: TurnUsage) -> Self:
        return cls(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
        )


class PublicMessage(FrozenSchema):
    id: EntityId
    turn_id: EntityId
    sequence_no: SequenceNumber
    role: Literal["assistant", "tool"]
    content: str | None
    tool_calls: tuple[PublicToolCall, ...] | None = None
    tool_call_id: str | None = None
    created_at: SseUtcDatetime

    @model_validator(mode="after")
    def validate_role_fields(self) -> PublicMessage:
        if self.role == "assistant":
            if self.tool_call_id is not None:
                raise ValueError("assistant messages cannot have tool_call_id")
            if self.content is None and not self.tool_calls:
                raise ValueError("assistant messages require content or tool_calls")
        elif self.tool_call_id is None or self.content is None or self.tool_calls is not None:
            raise ValueError(
                "tool messages require content and tool_call_id and cannot have tool_calls"
            )
        return self


class MessagePersistedData(FrozenSchema):
    message_kind: Literal["assistant", "tool"]
    completion_id: str | None = None
    tool_call_id: str | None = None
    usage: TurnUsageResponse | None = None
    message: PublicMessage

    @model_validator(mode="after")
    def validate_discriminator(self) -> MessagePersistedData:
        if self.message_kind != self.message.role:
            raise ValueError("message_kind must match message.role")
        if self.message_kind == "assistant":
            if self.completion_id is None or self.tool_call_id is not None:
                raise ValueError("assistant persisted events require only completion_id")
        else:
            if self.tool_call_id is None or self.completion_id is not None:
                raise ValueError("tool persisted events require only tool_call_id")
            if self.usage is not None:
                raise ValueError("tool persisted events cannot include usage")
        return self


class ToolStartedData(FrozenSchema):
    tool_call_id: str
    name: str


class ToolCompletedData(FrozenSchema):
    tool_call_id: str
    message_id: EntityId


class ToolFailedData(ToolCompletedData):
    code: str
    message: str


class LoopCompletedData(FrozenSchema):
    final_message_id: EntityId
    usage: TurnUsageResponse | None = None
    model_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    first_token_at: SseUtcDatetime | None = None
    finished_at: SseUtcDatetime


class LoopFailedData(FrozenSchema):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    usage: TurnUsageResponse | None = None
    model_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    first_token_at: SseUtcDatetime | None = None
    finished_at: SseUtcDatetime


class StreamResetData(FrozenSchema):
    reason: StreamResetReason


AgentEventData = Annotated[
    LoopStartedData
    | MessagePersistedData
    | ToolStartedData
    | ToolCompletedData
    | ToolFailedData
    | LoopCompletedData
    | LoopFailedData
    | StreamResetData,
    Field(union_mode="left_to_right"),
]


class AgentEventEnvelope(FrozenSchema):
    schema_version: Literal[1] = 1
    conversation_id: EntityId
    turn_id: EntityId
    type: AgentEventType
    created_at: SseUtcDatetime
    data: AgentEventData

    @model_validator(mode="after")
    def validate_event_data(self) -> AgentEventEnvelope:
        expected: dict[AgentEventType, type[FrozenSchema]] = {
            AgentEventType.LOOP_STARTED: LoopStartedData,
            AgentEventType.MESSAGE_PERSISTED: MessagePersistedData,
            AgentEventType.TOOL_STARTED: ToolStartedData,
            AgentEventType.TOOL_COMPLETED: ToolCompletedData,
            AgentEventType.TOOL_FAILED: ToolFailedData,
            AgentEventType.LOOP_COMPLETED: LoopCompletedData,
            AgentEventType.LOOP_FAILED: LoopFailedData,
            AgentEventType.STREAM_RESET: StreamResetData,
        }
        if not isinstance(self.data, expected[self.type]):
            raise ValueError(f"data does not match event type {self.type}")
        return self


class DoneFrame(RootModel[Literal["[DONE]"]]):
    """The sole successful Agent Loop terminal data frame."""
