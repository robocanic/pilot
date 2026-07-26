"""Reusable no-network streaming model and adapter for Agent tests."""

from collections.abc import AsyncIterator, Sequence
from typing import Annotated, Literal, override

from backend.app.agent import (
    BaseChatModelAdapter,
    CompatibilityProfile,
    PersistedMessage,
    ProviderConfig,
    ProviderState,
)
from backend.app.agent.providers import (
    OpenAIChatCompletionsAdapter,
    ProviderConfigurationError,
)
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    ToolCall,
    ToolCallChunk,
)
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

_ARGUMENTS = TypeAdapter(dict[str, JsonValue])


class _ScriptModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScriptedUsage(_ScriptModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ScriptedToolCall(_ScriptModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    argument_fragments: tuple[str, ...] = Field(min_length=1)


class ScriptedToolResponse(_ScriptModel):
    kind: Literal["tool_calls"] = "tool_calls"
    message_id: str = Field(min_length=1)
    calls: tuple[ScriptedToolCall, ...] = Field(min_length=1)
    reasoning_content: str | None = None
    provider_state: ProviderState | None = None
    usage: ScriptedUsage | None = None


class ScriptedTextResponse(_ScriptModel):
    kind: Literal["text"] = "text"
    message_id: str = Field(min_length=1)
    chunks: tuple[str, ...] = Field(min_length=1)
    finish_reason: str = Field(default="stop", min_length=1)
    provider_state: ProviderState | None = None
    usage: ScriptedUsage | None = None


class ScriptedFailure(_ScriptModel):
    kind: Literal["failure"] = "failure"
    message: str = Field(default="scripted model failure", min_length=1)


ScriptedStep = Annotated[
    ScriptedToolResponse | ScriptedTextResponse | ScriptedFailure,
    Field(discriminator="kind"),
]


def _usage_metadata(usage: ScriptedUsage | None) -> UsageMetadata | None:
    if usage is None:
        return None
    return UsageMetadata(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        total_tokens=usage.total_tokens,
    )


class ScriptedStreamingChatModel(BaseChatModel):
    """A deterministic multi-call streaming model with no transport client."""

    script: tuple[ScriptedStep, ...]
    call_count: int = 0
    observed_messages: list[tuple[BaseMessage, ...]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "plan06-scripted-streaming"

    @override
    def bind_tools(
        self,
        tools: Sequence[object],
        *,
        tool_choice: str | None = None,
        **kwargs: object,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        del tools, tool_choice, kwargs
        return self.bind()

    def _next_step(
        self,
        messages: list[BaseMessage],
    ) -> ScriptedToolResponse | ScriptedTextResponse:
        self.observed_messages.append(tuple(messages))
        if self.call_count >= len(self.script):
            raise AssertionError("scripted model received an unexpected extra call")
        step = self.script[self.call_count]
        self.call_count += 1
        if isinstance(step, ScriptedFailure):
            raise RuntimeError(step.message)
        if not isinstance(step, ScriptedToolResponse | ScriptedTextResponse):
            raise AssertionError("scripted model received an invalid step")
        return step

    def _complete_message(
        self,
        step: ScriptedToolResponse | ScriptedTextResponse,
    ) -> AIMessage:
        if isinstance(step, ScriptedTextResponse):
            text_kwargs: dict[str, object] = {}
            if step.provider_state is not None:
                text_kwargs["provider_state"] = step.provider_state.root
            return AIMessage(
                content="".join(step.chunks),
                id=step.message_id,
                additional_kwargs=text_kwargs,
                response_metadata={"finish_reason": step.finish_reason},
                usage_metadata=_usage_metadata(step.usage),
            )
        tool_calls: list[ToolCall] = []
        for call in step.calls:
            tool_calls.append(
                ToolCall(
                    id=call.id,
                    name=call.name,
                    args=_ARGUMENTS.validate_json("".join(call.argument_fragments)),
                    type="tool_call",
                )
            )
        tool_kwargs: dict[str, object] = {}
        if step.reasoning_content is not None:
            tool_kwargs["reasoning_content"] = step.reasoning_content
        if step.provider_state is not None:
            tool_kwargs["provider_state"] = step.provider_state.root
        return AIMessage(
            content="",
            id=step.message_id,
            tool_calls=tool_calls,
            additional_kwargs=tool_kwargs,
            response_metadata={"finish_reason": "tool_calls"},
            usage_metadata=_usage_metadata(step.usage),
        )

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        step = self._next_step(messages)
        return ChatResult(
            generations=[ChatGeneration(message=self._complete_message(step))]
        )

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        step = self._next_step(messages)
        return ChatResult(
            generations=[ChatGeneration(message=self._complete_message(step))]
        )

    @override
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        del stop, run_manager, kwargs
        step = self._next_step(messages)
        if isinstance(step, ScriptedTextResponse):
            for index, text in enumerate(step.chunks):
                is_last = index == len(step.chunks) - 1
                text_chunk_kwargs: dict[str, object] = {}
                if index == 0 and step.provider_state is not None:
                    text_chunk_kwargs["provider_state"] = step.provider_state.root
                yield ChatGenerationChunk(
                    message=AIMessageChunk(
                        content=text,
                        id=step.message_id,
                        additional_kwargs=text_chunk_kwargs,
                        response_metadata=(
                            {"finish_reason": step.finish_reason}
                            if is_last
                            else {}
                        ),
                        usage_metadata=(
                            _usage_metadata(step.usage) if is_last else None
                        ),
                    )
                )
            return

        total_fragments = sum(len(call.argument_fragments) for call in step.calls)
        fragment_number = 0
        for call_index, call in enumerate(step.calls):
            for argument_index, fragment in enumerate(call.argument_fragments):
                fragment_number += 1
                is_last = fragment_number == total_fragments
                tool_call_chunk = ToolCallChunk(
                    name=call.name if argument_index == 0 else None,
                    args=fragment,
                    id=call.id if argument_index == 0 else None,
                    index=call_index,
                    type="tool_call_chunk",
                )
                tool_chunk_kwargs: dict[str, object] = {}
                if fragment_number == 1 and step.reasoning_content is not None:
                    tool_chunk_kwargs["reasoning_content"] = step.reasoning_content
                if fragment_number == 1 and step.provider_state is not None:
                    tool_chunk_kwargs["provider_state"] = step.provider_state.root
                yield ChatGenerationChunk(
                    message=AIMessageChunk(
                        content="",
                        id=step.message_id,
                        tool_call_chunks=[tool_call_chunk],
                        additional_kwargs=tool_chunk_kwargs,
                        response_metadata=(
                            {"finish_reason": "tool_calls"} if is_last else {}
                        ),
                        usage_metadata=(
                            _usage_metadata(step.usage) if is_last else None
                        ),
                    )
                )


class FakeChatModelAdapter(BaseChatModelAdapter):
    """Explicit adapter fake that delegates persisted-message normalization."""

    def __init__(
        self,
        model: ScriptedStreamingChatModel,
        profile: CompatibilityProfile = CompatibilityProfile.CUSTOM,
    ) -> None:
        self.model = model
        self.profile = profile
        self.created_with: list[ProviderConfig] = []
        self._message_adapter = OpenAIChatCompletionsAdapter(profile)

    @override
    def create_model(self, config: ProviderConfig) -> BaseChatModel:
        if config.compatibility_profile is not self.profile:
            raise ProviderConfigurationError(
                "provider_profile_mismatch",
                "The fake adapter cannot serve the configured profile.",
            )
        self.created_with.append(config)
        return self.model

    @override
    def restore_message(self, message: PersistedMessage) -> BaseMessage:
        restored = self._message_adapter.restore_message(message)
        if isinstance(restored, AIMessage) and message.provider_state is not None:
            restored.additional_kwargs["provider_state"] = message.provider_state.root
        return restored

    @override
    def extract_provider_state(self, message: AIMessage) -> ProviderState | None:
        scripted_state = message.additional_kwargs.get("provider_state")
        if scripted_state is not None:
            try:
                return ProviderState.model_validate(scripted_state)
            except ValidationError as exc:
                raise ProviderConfigurationError(
                    "invalid_scripted_provider_state",
                    "The scripted provider state is invalid.",
                ) from exc
        return self._message_adapter.extract_provider_state(message)
