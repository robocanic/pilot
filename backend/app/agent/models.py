"""Framework-neutral Agent data models frozen by Phase 1 Plan 02."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from backend.app.common.provider import CompatibilityProfile, ProviderName
from backend.app.schemas import AgentEventEnvelope, OpenAIChatCompletionChunk
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    RootModel,
    SecretStr,
    model_validator,
)


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class AgentStatus(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    FAILED = "failed"


class TurnStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TurnUsage(FrozenModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)

    def add(self, other: "TurnUsage | None") -> "TurnUsage":
        if other is None:
            return self
        return TurnUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class AgentExecutionContext(FrozenModel):
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    request_message_id: int = Field(gt=0)
    turn_id: int = Field(gt=0)


class ProviderState(RootModel[dict[str, JsonValue]]):
    model_config = ConfigDict(frozen=True)


class ToolCallFunction(FrozenModel):
    name: str = Field(min_length=1)
    arguments: str


class PersistedToolCall(FrozenModel):
    id: str = Field(min_length=1)
    type: Literal["function"] = "function"
    function: ToolCallFunction


class PersistedMessage(FrozenModel):
    id: int = Field(gt=0)
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    sequence_no: int = Field(gt=0)
    role: MessageRole
    content: str | None = None
    tool_calls: tuple[PersistedToolCall, ...] | None = None
    tool_call_id: str | None = None
    request_message_id: int | None = Field(default=None, gt=0)
    turn_id: int | None = Field(default=None, gt=0)
    provider_state: ProviderState | None = None
    created_at: datetime | None = None

    @model_validator(mode="after")
    def validate_role_shape(self) -> "PersistedMessage":
        if self.role is MessageRole.USER:
            if self.content is None:
                raise ValueError("user messages require content")
            if any(
                value is not None
                for value in (
                    self.tool_calls,
                    self.tool_call_id,
                    self.request_message_id,
                    self.turn_id,
                    self.provider_state,
                )
            ):
                raise ValueError("user message contains assistant/tool-only fields")
        elif self.role is MessageRole.ASSISTANT:
            if self.request_message_id is None:
                raise ValueError("assistant messages require request_message_id")
            if self.turn_id is None:
                raise ValueError("assistant messages require turn_id")
            if self.content is None and not self.tool_calls:
                raise ValueError("assistant messages require content or tool_calls")
            if self.tool_call_id is not None:
                raise ValueError("assistant messages cannot have tool_call_id")
        else:
            if (
                self.content is None
                or self.tool_call_id is None
                or self.request_message_id is None
                or self.turn_id is None
            ):
                raise ValueError(
                    "tool messages require content, tool_call_id, request_message_id, and turn_id"
                )
            if self.tool_calls is not None or self.provider_state is not None:
                raise ValueError("tool messages cannot have tool_calls or provider_state")
        return self


class ProviderConfig(FrozenModel):
    provider: Literal[ProviderName.OPENAI_CHAT_COMPLETIONS]
    compatibility_profile: CompatibilityProfile
    model: str = Field(min_length=1)
    base_url: AnyHttpUrl
    api_key: SecretStr
    request_timeout_seconds: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    stream_usage: bool = False


class ToolInvocation(FrozenModel):
    tool_call_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: str
    index: int = Field(ge=0)
    context: AgentExecutionContext


class ToolExecutionResult(FrozenModel):
    success: bool
    content: str
    error_code: str | None = None

    @model_validator(mode="after")
    def validate_error(self) -> "ToolExecutionResult":
        if self.success == (self.error_code is not None):
            raise ValueError("success results omit error_code; failures require it")
        return self


class InternalMessagePersisted(FrozenModel):
    type: Literal["message.persisted"] = "message.persisted"
    message: PersistedMessage
    completion_id: str | None = None
    usage: TurnUsage | None = None


class InternalToolStarted(FrozenModel):
    type: Literal["tool.started"] = "tool.started"
    invocation: ToolInvocation


class InternalToolCompleted(FrozenModel):
    type: Literal["tool.completed"] = "tool.completed"
    tool_call_id: str = Field(min_length=1)
    message_id: int = Field(gt=0)


class InternalToolFailed(FrozenModel):
    type: Literal["tool.failed"] = "tool.failed"
    tool_call_id: str = Field(min_length=1)
    message_id: int = Field(gt=0)
    error_code: str = Field(min_length=1)


InternalAgentEventValue = Annotated[
    InternalMessagePersisted | InternalToolStarted | InternalToolCompleted | InternalToolFailed,
    Field(discriminator="type"),
]


class InternalAgentEvent(RootModel[InternalAgentEventValue]):
    model_config = ConfigDict(frozen=True)


class OutboundChatCompletion(FrozenModel):
    kind: Literal["chat_completion"] = "chat_completion"
    data: OpenAIChatCompletionChunk


class OutboundAgentEvent(FrozenModel):
    kind: Literal["agent_event"] = "agent_event"
    data: AgentEventEnvelope


class OutboundDone(FrozenModel):
    kind: Literal["done"] = "done"
    data: Literal["[DONE]"] = "[DONE]"


OutboundStreamEventValue = Annotated[
    OutboundChatCompletion | OutboundAgentEvent | OutboundDone,
    Field(discriminator="kind"),
]


class OutboundStreamEvent(RootModel[OutboundStreamEventValue]):
    """Provider-neutral event before the Redis adapter assigns a Stream ID."""

    model_config = ConfigDict(frozen=True)


class AgentLoopLaunchRequest(FrozenModel):
    context: AgentExecutionContext


class TurnTerminalSummary(FrozenModel):
    turn_status: TurnStatus
    final_message_id: int | None = Field(default=None, gt=0)
    model_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    usage: TurnUsage | None = None
    first_token_at: datetime | None = None
    finished_at: datetime
    error_code: str | None = None
    error_message: str | None = None

    @model_validator(mode="after")
    def validate_terminal_shape(self) -> "TurnTerminalSummary":
        if self.turn_status is TurnStatus.RUNNING:
            raise ValueError("TurnTerminalSummary requires a terminal turn_status")
        if self.turn_status is TurnStatus.COMPLETED:
            if self.final_message_id is None:
                raise ValueError("completed TurnTerminalSummary requires final_message_id")
            if self.error_code is not None or self.error_message is not None:
                raise ValueError("completed TurnTerminalSummary cannot include error fields")
        else:
            if self.error_code is None or self.error_message is None:
                raise ValueError("failed TurnTerminalSummary requires error_code and error_message")
        return self


class TurnStreamState(FrozenModel):
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    turn_id: int = Field(gt=0)
    turn_status: TurnStatus
