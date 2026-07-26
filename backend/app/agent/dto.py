"""Framework-neutral Agent DTOs frozen by Phase 1 Plan 02."""

from enum import StrEnum
from typing import Annotated, Literal

from backend.app.schemas import HarnessEventEnvelope, OpenAIChatCompletionChunk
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


class ProviderName(StrEnum):
    OPENAI_CHAT_COMPLETIONS = "openai_chat_completions"


class CompatibilityProfile(StrEnum):
    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"
    CUSTOM = "custom"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class AgentStatus(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    FAILED = "failed"


class AgentExecutionContext(FrozenModel):
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    request_message_id: int = Field(gt=0)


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
    provider_state: ProviderState | None = None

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
                    self.provider_state,
                )
            ):
                raise ValueError("user message contains assistant/tool-only fields")
        elif self.role is MessageRole.ASSISTANT:
            if self.request_message_id is None:
                raise ValueError("assistant messages require request_message_id")
            if self.content is None and not self.tool_calls:
                raise ValueError("assistant messages require content or tool_calls")
            if self.tool_call_id is not None:
                raise ValueError("assistant messages cannot have tool_call_id")
        else:
            if (
                self.content is None
                or self.tool_call_id is None
                or self.request_message_id is None
            ):
                raise ValueError("tool messages require content, tool_call_id, and request_message_id")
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


class InternalToolStarted(FrozenModel):
    type: Literal["tool.started"] = "tool.started"
    invocation: ToolInvocation


class InternalToolCompleted(FrozenModel):
    type: Literal["tool.completed"] = "tool.completed"
    invocation: ToolInvocation
    result: ToolExecutionResult
    message: PersistedMessage


class InternalToolFailed(FrozenModel):
    type: Literal["tool.failed"] = "tool.failed"
    invocation: ToolInvocation
    result: ToolExecutionResult
    message: PersistedMessage


InternalAgentEventValue = Annotated[
    InternalMessagePersisted | InternalToolStarted | InternalToolCompleted | InternalToolFailed,
    Field(discriminator="type"),
]


class InternalAgentEvent(RootModel[InternalAgentEventValue]):
    model_config = ConfigDict(frozen=True)


class OutboundChatCompletion(FrozenModel):
    kind: Literal["chat_completion"] = "chat_completion"
    data: OpenAIChatCompletionChunk


class OutboundHarnessEvent(FrozenModel):
    kind: Literal["harness_event"] = "harness_event"
    data: HarnessEventEnvelope


class OutboundDone(FrozenModel):
    kind: Literal["done"] = "done"
    data: Literal["[DONE]"] = "[DONE]"


OutboundStreamEventValue = Annotated[
    OutboundChatCompletion | OutboundHarnessEvent | OutboundDone,
    Field(discriminator="kind"),
]


class OutboundStreamEvent(RootModel[OutboundStreamEventValue]):
    """Provider-neutral event before the Redis adapter assigns a Stream ID."""

    model_config = ConfigDict(frozen=True)


class AgentLoopLaunchRequest(FrozenModel):
    context: AgentExecutionContext


class ConversationStreamState(FrozenModel):
    user_id: int = Field(gt=0)
    conversation_id: int = Field(gt=0)
    request_message_id: int | None = Field(default=None, gt=0)
    agent_status: AgentStatus

