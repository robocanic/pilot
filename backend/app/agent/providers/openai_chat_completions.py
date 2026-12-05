"""OpenAI-compatible Chat Completions provider implementation."""

from collections.abc import Sequence
from typing import override

from backend.app.agent.contracts import BaseChatModelAdapter
from backend.app.agent.models import (
    MessageRole,
    PersistedMessage,
    ProviderConfig,
    ProviderState,
)
from backend.app.agent.providers.base import (
    ProviderAdapterRegistry,
    ProviderConfigurationError,
)
from backend.app.agent.providers.profiles import get_profile_capabilities
from backend.app.agent.tools.base import TOOL_JSON_OBJECT_ADAPTER
from backend.app.common.provider import CompatibilityProfile, ProviderName
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    BaseMessageChunk,
    HumanMessage,
    InvalidToolCall,
    ToolCall,
    ToolMessage,
)
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI
from pydantic import PrivateAttr, ValidationError

_TOOL_ARGUMENTS = TOOL_JSON_OBJECT_ADAPTER
_PROFILE_STATE_FIELD = "compatibility_profile"
_REASONING_STATE_FIELD = "reasoning_content"


def _read_reasoning_delta(chunk: dict[str, object]) -> str | None:
    choices = chunk.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return None
    delta = first_choice.get("delta")
    if not isinstance(delta, dict):
        return None
    reasoning = delta.get(_REASONING_STATE_FIELD)
    return reasoning if isinstance(reasoning, str) else None


class _ProfiledChatOpenAI(ChatOpenAI):
    """Reject request options forbidden by the selected explicit profile."""

    _compatibility_profile: CompatibilityProfile = PrivateAttr()

    @override
    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> dict[str, object]:
        capabilities = get_profile_capabilities(self._compatibility_profile)
        forbidden = capabilities.unsupported_optional_parameters.intersection(kwargs)
        if self.stream_usage:
            forbidden = forbidden - {"stream_options"}
        if forbidden:
            raise ProviderConfigurationError(
                "unsupported_provider_parameter",
                "The configured provider profile does not support a requested option.",
            )
        return super()._get_request_payload(input_, stop=stop, **kwargs)


class _DeepSeekChatOpenAI(_ProfiledChatOpenAI):
    """ChatOpenAI extension limited to DeepSeek's required continuation field."""

    @override
    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> dict[str, object]:
        source_messages = self._convert_input(input_).to_messages()
        payload = super()._get_request_payload(
            input_,
            stop=stop,
            **kwargs,
        )
        wire_messages = payload.get("messages")
        if not isinstance(wire_messages, list):
            return payload
        for source, wire_message in zip(source_messages, wire_messages, strict=True):
            if not isinstance(source, AIMessage) or not isinstance(wire_message, dict):
                continue
            reasoning = source.additional_kwargs.get(_REASONING_STATE_FIELD)
            if isinstance(reasoning, str):
                wire_message[_REASONING_STATE_FIELD] = reasoning
        return payload

    @override
    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict[str, object],
        default_chunk_class: type[BaseMessageChunk],
        base_generation_info: dict[str, object] | None,
    ) -> ChatGenerationChunk | None:
        generation = super()._convert_chunk_to_generation_chunk(
            chunk,
            default_chunk_class,
            base_generation_info,
        )
        reasoning = _read_reasoning_delta(chunk)
        if (
            generation is not None
            and reasoning is not None
            and isinstance(generation.message, AIMessageChunk)
        ):
            generation.message.additional_kwargs[_REASONING_STATE_FIELD] = reasoning
        return generation


class OpenAIChatCompletionsAdapter(BaseChatModelAdapter):
    """Create and normalize one explicit OpenAI-compatible profile."""

    def __init__(self, profile: CompatibilityProfile) -> None:
        self.profile = profile
        get_profile_capabilities(profile)

    @override
    def create_model(self, config: ProviderConfig) -> BaseChatModel:
        if config.provider is not ProviderName.OPENAI_CHAT_COMPLETIONS:
            raise ProviderConfigurationError(
                "provider_config_mismatch",
                "The adapter cannot serve the configured provider.",
            )
        if config.compatibility_profile is not self.profile:
            raise ProviderConfigurationError(
                "provider_profile_mismatch",
                "The adapter cannot serve the configured compatibility profile.",
            )

        try:
            model_kwargs = {
                "model_name": config.model,
                "openai_api_key": config.api_key,
                "openai_api_base": str(config.base_url),
                "request_timeout": config.request_timeout_seconds,
                "max_retries": config.max_retries,
                "streaming": True,
                "stream_usage": config.stream_usage,
                "use_responses_api": False,
            }
            model: _ProfiledChatOpenAI
            if self.profile is CompatibilityProfile.DEEPSEEK:
                model = _DeepSeekChatOpenAI.model_validate(model_kwargs)
            else:
                model = _ProfiledChatOpenAI.model_validate(model_kwargs)
            model._compatibility_profile = self.profile
            return model
        except Exception as exc:
            raise ProviderConfigurationError(
                "provider_model_initialization_failed",
                "The provider model could not be initialized.",
            ) from exc

    @override
    def restore_message(self, message: PersistedMessage) -> BaseMessage:
        if message.role is MessageRole.USER:
            if message.content is None:
                raise ProviderConfigurationError(
                    "invalid_persisted_message",
                    "The persisted user message is incomplete.",
                )
            return HumanMessage(content=message.content, id=str(message.id))

        if message.role is MessageRole.TOOL:
            if message.content is None or message.tool_call_id is None:
                raise ProviderConfigurationError(
                    "invalid_persisted_message",
                    "The persisted tool message is incomplete.",
                )
            return ToolMessage(
                content=message.content,
                tool_call_id=message.tool_call_id,
                id=str(message.id),
            )

        tool_calls, invalid_tool_calls = self._restore_tool_calls(message)
        additional_kwargs: dict[str, object] = {}
        reasoning = (
            self._restore_reasoning_content(message.provider_state)
            if (tool_calls or invalid_tool_calls)
            else None
        )
        if reasoning is not None:
            additional_kwargs[_REASONING_STATE_FIELD] = reasoning
        return AIMessage(
            content=message.content or "",
            id=str(message.id),
            tool_calls=tool_calls,
            invalid_tool_calls=invalid_tool_calls,
            additional_kwargs=additional_kwargs,
        )

    @override
    def extract_provider_state(self, message: AIMessage) -> ProviderState | None:
        capabilities = get_profile_capabilities(self.profile)
        if not capabilities.supports_reasoning_continuation or not (
            message.tool_calls or message.invalid_tool_calls
        ):
            return None
        reasoning = message.additional_kwargs.get(_REASONING_STATE_FIELD)
        if not isinstance(reasoning, str):
            return None
        return ProviderState(
            {
                _PROFILE_STATE_FIELD: self.profile.value,
                _REASONING_STATE_FIELD: reasoning,
            }
        )

    def _restore_tool_calls(
        self,
        message: PersistedMessage,
    ) -> tuple[list[ToolCall], list[InvalidToolCall]]:
        restored: list[ToolCall] = []
        invalid: list[InvalidToolCall] = []
        for tool_call in message.tool_calls or ():
            try:
                arguments = _TOOL_ARGUMENTS.validate_json(
                    tool_call.function.arguments
                )
            except ValidationError:
                invalid.append(
                    InvalidToolCall(
                        name=tool_call.function.name,
                        args=tool_call.function.arguments,
                        id=tool_call.id,
                        error=None,
                        type="invalid_tool_call",
                    )
                )
                continue
            restored.append(
                ToolCall(
                    name=tool_call.function.name,
                    args=arguments,
                    id=tool_call.id,
                    type="tool_call",
                )
            )
        return restored, invalid

    def _restore_reasoning_content(
        self,
        state: ProviderState | None,
    ) -> str | None:
        if self.profile is not CompatibilityProfile.DEEPSEEK or state is None:
            return None
        if state.root.get(_PROFILE_STATE_FIELD) != self.profile.value:
            return None
        reasoning = state.root.get(_REASONING_STATE_FIELD)
        return reasoning if isinstance(reasoning, str) else None


def create_provider_registry() -> ProviderAdapterRegistry:
    registry = ProviderAdapterRegistry()
    for profile in CompatibilityProfile:
        registry.register(
            ProviderName.OPENAI_CHAT_COMPLETIONS,
            profile,
            OpenAIChatCompletionsAdapter(profile),
        )
    return registry


def supported_profiles() -> Sequence[CompatibilityProfile]:
    return tuple(CompatibilityProfile)
