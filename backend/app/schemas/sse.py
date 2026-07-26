"""Public Phase 1 SSE schemas."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator


class FrozenSchema(BaseModel):
    """Immutable schema with strict unknown-field rejection."""

    model_config = ConfigDict(extra="forbid", frozen=True)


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


class HarnessEventType(StrEnum):
    LOOP_STARTED = "harness.loop.started"
    MESSAGE_PERSISTED = "harness.message.persisted"
    TOOL_STARTED = "harness.tool.started"
    TOOL_COMPLETED = "harness.tool.completed"
    TOOL_FAILED = "harness.tool.failed"
    LOOP_COMPLETED = "harness.loop.completed"
    LOOP_FAILED = "harness.loop.failed"
    STREAM_RESET = "harness.stream.reset"


class StreamResetReason(StrEnum):
    CURSOR_EXPIRED = "cursor_expired"
    STREAM_MISSING = "stream_missing"
    TERMINAL_STREAM_MISSING = "terminal_stream_missing"
    CORRUPT_EVENT = "corrupt_event"


class LoopStartedData(FrozenSchema):
    provider: str
    model: str


class PublicToolCallFunction(FrozenSchema):
    name: str
    arguments: str


class PublicToolCall(FrozenSchema):
    id: str
    type: Literal["function"] = "function"
    function: PublicToolCallFunction


class PublicMessage(FrozenSchema):
    id: str
    conversation_id: str
    sequence_no: str
    request_message_id: str
    role: Literal["assistant", "tool"]
    content: str | None
    tool_calls: tuple[PublicToolCall, ...] | None = None
    tool_call_id: str | None = None

    @model_validator(mode="after")
    def validate_role_fields(self) -> "PublicMessage":
        if self.role == "assistant" and self.tool_call_id is not None:
            raise ValueError("assistant messages cannot have tool_call_id")
        if self.role == "tool" and (self.tool_call_id is None or self.tool_calls is not None):
            raise ValueError("tool messages require tool_call_id and cannot have tool_calls")
        return self


class MessagePersistedData(FrozenSchema):
    message_kind: Literal["assistant", "tool"]
    completion_id: str | None = None
    tool_call_id: str | None = None
    message: PublicMessage

    @model_validator(mode="after")
    def validate_discriminator(self) -> "MessagePersistedData":
        if self.message_kind != self.message.role:
            raise ValueError("message_kind must match message.role")
        if self.message_kind == "assistant":
            if self.completion_id is None or self.tool_call_id is not None:
                raise ValueError("assistant persisted events require only completion_id")
        elif self.tool_call_id is None or self.completion_id is not None:
            raise ValueError("tool persisted events require only tool_call_id")
        return self


class ToolStartedData(FrozenSchema):
    tool_call_id: str
    name: str


class ToolCompletedData(FrozenSchema):
    tool_call_id: str
    message_id: str


class ToolFailedData(ToolCompletedData):
    code: str
    message: str


class LoopCompletedData(FrozenSchema):
    final_message_id: str


class LoopFailedData(FrozenSchema):
    code: str
    message: str


class StreamResetData(FrozenSchema):
    reason: StreamResetReason


HarnessEventData = Annotated[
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


class HarnessEventEnvelope(FrozenSchema):
    schema_version: Literal[1] = 1
    conversation_id: str = Field(pattern=r"^[1-9][0-9]*$")
    request_message_id: str = Field(pattern=r"^[1-9][0-9]*$")
    type: HarnessEventType
    created_at: datetime
    data: HarnessEventData

    @model_validator(mode="after")
    def validate_event_data(self) -> "HarnessEventEnvelope":
        expected: dict[HarnessEventType, type[FrozenSchema]] = {
            HarnessEventType.LOOP_STARTED: LoopStartedData,
            HarnessEventType.MESSAGE_PERSISTED: MessagePersistedData,
            HarnessEventType.TOOL_STARTED: ToolStartedData,
            HarnessEventType.TOOL_COMPLETED: ToolCompletedData,
            HarnessEventType.TOOL_FAILED: ToolFailedData,
            HarnessEventType.LOOP_COMPLETED: LoopCompletedData,
            HarnessEventType.LOOP_FAILED: LoopFailedData,
            HarnessEventType.STREAM_RESET: StreamResetData,
        }
        if not isinstance(self.data, expected[self.type]):
            raise ValueError(f"data does not match event type {self.type}")
        return self


class DoneFrame(RootModel[Literal["[DONE]"]]):
    """The sole successful Agent Loop terminal data frame."""
