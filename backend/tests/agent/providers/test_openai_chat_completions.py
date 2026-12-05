"""OpenAI-compatible production adapter tests with no external requests."""

from collections.abc import Mapping

import pytest
from backend.app.agent import (
    CompatibilityProfile,
    MessageRole,
    PersistedMessage,
    PersistedToolCall,
    ProviderConfig,
    ProviderName,
    ProviderState,
    ToolCallFunction,
)
from backend.app.agent.providers import (
    OpenAIChatCompletionsAdapter,
    ProviderConfigurationError,
)
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
)
from langchain_core.messages.utils import message_chunk_to_message
from langchain_openai import ChatOpenAI

SECRET = "provider-secret-must-stay-private"


def provider_config(
    profile: CompatibilityProfile,
    *,
    stream_usage: bool = False,
) -> ProviderConfig:
    return ProviderConfig.model_validate(
        {
            "provider": ProviderName.OPENAI_CHAT_COMPLETIONS,
            "compatibility_profile": profile,
            "model": "unit-test-model",
            "base_url": "https://example.invalid/v1",
            "api_key": SECRET,
            "request_timeout_seconds": 17,
            "max_retries": 3,
            "stream_usage": stream_usage,
        }
    )


@pytest.mark.parametrize("profile", list(CompatibilityProfile))
def test_create_model_is_chat_completions_only_and_masks_secret(
    profile: CompatibilityProfile,
) -> None:
    model = OpenAIChatCompletionsAdapter(profile).create_model(
        provider_config(profile)
    )

    assert isinstance(model, ChatOpenAI)
    assert model.streaming
    assert model.use_responses_api is False
    assert model.stream_usage is False
    assert model.request_timeout == 17
    assert model.max_retries == 3
    assert SECRET not in repr(model)
    assert set(model._default_params) == {"model", "stream"}


def test_adapter_does_not_infer_profile_from_base_url() -> None:
    config = provider_config(CompatibilityProfile.CUSTOM).model_copy(
        update={"base_url": "https://api.deepseek.example/v1"}
    )
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)

    with pytest.raises(ProviderConfigurationError) as caught:
        adapter.create_model(config)

    assert caught.value.code == "provider_profile_mismatch"
    assert SECRET not in str(caught.value)


def test_restore_user_assistant_and_tool_messages() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.OPENAI)
    user = PersistedMessage(
        id=1,
        user_id=9,
        conversation_id=8,
        sequence_no=1,
        role=MessageRole.USER,
        content="question",
    )
    assistant = PersistedMessage(
        id=2,
        user_id=9,
        conversation_id=8,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        request_message_id=1,
        turn_id=1,
        tool_calls=(
            PersistedToolCall(
                id="call_1",
                function=ToolCallFunction(
                    name="lookup",
                    arguments='{"city":"杭州"}',
                ),
            ),
        ),
    )
    tool = PersistedMessage(
        id=3,
        user_id=9,
        conversation_id=8,
        sequence_no=3,
        role=MessageRole.TOOL,
        content="sunny",
        tool_call_id="call_1",
        request_message_id=1,
        turn_id=1,
    )

    restored_user = adapter.restore_message(user)
    restored_assistant = adapter.restore_message(assistant)
    restored_tool = adapter.restore_message(tool)

    assert isinstance(restored_user, HumanMessage)
    assert restored_user.content == "question"
    assert isinstance(restored_assistant, AIMessage)
    assert restored_assistant.tool_calls == [
        {
            "name": "lookup",
            "args": {"city": "杭州"},
            "id": "call_1",
            "type": "tool_call",
        }
    ]
    assert isinstance(restored_tool, ToolMessage)
    assert restored_tool.tool_call_id == "call_1"


def test_deepseek_state_is_whitelisted_restored_and_forwarded() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)
    persisted = PersistedMessage(
        id=2,
        user_id=9,
        conversation_id=8,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        request_message_id=1,
        turn_id=1,
        tool_calls=(
            PersistedToolCall(
                id="call_1",
                function=ToolCallFunction(name="lookup", arguments="{}"),
            ),
        ),
        provider_state=ProviderState(
            {
                "compatibility_profile": "deepseek",
                "reasoning_content": "continuation-token",
                "raw_response": {"secret": "must-be-dropped"},
                "api_key": SECRET,
            }
        ),
    )

    restored = adapter.restore_message(persisted)
    assert isinstance(restored, AIMessage)
    assert restored.additional_kwargs == {
        "reasoning_content": "continuation-token"
    }

    model = adapter.create_model(provider_config(CompatibilityProfile.DEEPSEEK))
    assert isinstance(model, ChatOpenAI)
    payload = model._get_request_payload([restored])
    messages = payload["messages"]
    assert isinstance(messages, list)
    wire_message = messages[0]
    assert isinstance(wire_message, Mapping)
    assert wire_message["reasoning_content"] == "continuation-token"
    serialized_payload = repr(payload)
    assert SECRET not in serialized_payload
    assert "raw_response" not in serialized_payload


def test_switching_profile_drops_incompatible_provider_state() -> None:
    persisted = PersistedMessage(
        id=2,
        user_id=9,
        conversation_id=8,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="answer",
        request_message_id=1,
        turn_id=1,
        provider_state=ProviderState(
            {
                "compatibility_profile": "deepseek",
                "reasoning_content": "private",
            }
        ),
    )

    for profile in (
        CompatibilityProfile.OPENAI,
        CompatibilityProfile.QWEN,
        CompatibilityProfile.CUSTOM,
    ):
        restored = OpenAIChatCompletionsAdapter(profile).restore_message(
            persisted
        )
        assert isinstance(restored, AIMessage)
        assert restored.additional_kwargs == {}


def test_final_deepseek_message_drops_stale_reasoning_state() -> None:
    persisted = PersistedMessage(
        id=2,
        user_id=9,
        conversation_id=8,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="done",
        request_message_id=1,
        turn_id=1,
        provider_state=ProviderState(
            {
                "compatibility_profile": "deepseek",
                "reasoning_content": "stale-private-state",
            }
        ),
    )

    restored = OpenAIChatCompletionsAdapter(
        CompatibilityProfile.DEEPSEEK
    ).restore_message(persisted)

    assert isinstance(restored, AIMessage)
    assert restored.additional_kwargs == {}


@pytest.mark.parametrize(
    ("profile", "parameter"),
    [
        (CompatibilityProfile.DEEPSEEK, "parallel_tool_calls"),
        (CompatibilityProfile.DEEPSEEK, "strict"),
        (CompatibilityProfile.QWEN, "enable_thinking"),
        (CompatibilityProfile.CUSTOM, "parallel_tool_calls"),
    ],
)
def test_profile_rejects_explicitly_unsupported_request_parameters(
    profile: CompatibilityProfile,
    parameter: str,
) -> None:
    model = OpenAIChatCompletionsAdapter(profile).create_model(
        provider_config(profile)
    )

    with pytest.raises(ProviderConfigurationError) as caught:
        model._get_request_payload(
            [HumanMessage(content="hello")],
            **{parameter: True},
        )

    assert caught.value.code == "unsupported_provider_parameter"


def test_extract_state_requires_tool_calls_and_drops_private_extras() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)
    message = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "call_1",
                "name": "lookup",
                "args": {},
                "type": "tool_call",
            }
        ],
        additional_kwargs={
            "reasoning_content": "required-continuation",
            "raw_response": {"hidden": True},
            "api_key": SECRET,
            "traceback": "private stack",
        },
    )

    state = adapter.extract_provider_state(message)

    assert state == ProviderState(
        {
            "compatibility_profile": "deepseek",
            "reasoning_content": "required-continuation",
        }
    )
    assert SECRET not in repr(state)
    assert adapter.extract_provider_state(
        AIMessage(
            content="done",
            additional_kwargs={"reasoning_content": "not needed"},
        )
    ) is None


def test_deepseek_stream_chunks_preserve_fragmented_reasoning_state() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)
    model = adapter.create_model(provider_config(CompatibilityProfile.DEEPSEEK))
    assert isinstance(model, ChatOpenAI)
    first = model._convert_chunk_to_generation_chunk(
        {
            "model": "unit-test-model",
            "choices": [
                {
                    "delta": {
                        "content": "",
                        "reasoning_content": "reason-",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "lookup",
                                    "arguments": '{"city":"杭',
                                },
                            }
                        ],
                    },
                    "finish_reason": None,
                }
            ],
        },
        AIMessageChunk,
        None,
    )
    second = model._convert_chunk_to_generation_chunk(
        {
            "model": "unit-test-model",
            "choices": [
                {
                    "delta": {
                        "content": "",
                        "reasoning_content": "token",
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": '州"}'},
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
        },
        AIMessageChunk,
        None,
    )
    assert first is not None
    assert second is not None
    combined = first.message + second.message
    complete = message_chunk_to_message(combined)
    assert isinstance(complete, AIMessage)
    assert complete.tool_calls[0]["args"] == {"city": "杭州"}
    state = adapter.extract_provider_state(complete)
    assert state is not None
    assert state.root["reasoning_content"] == "reason-token"


def test_adapter_passes_config_stream_usage_and_handles_empty_choices_usage_chunk() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)
    model = adapter.create_model(
        provider_config(CompatibilityProfile.DEEPSEEK, stream_usage=True)
    )
    assert isinstance(model, ChatOpenAI)
    assert model.stream_usage is True

    chunk = model._convert_chunk_to_generation_chunk(
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
            },
        },
        AIMessageChunk,
        None,
    )
    assert chunk is not None
    assert isinstance(chunk.message, AIMessageChunk)
    assert chunk.message.usage_metadata is not None
    assert chunk.message.usage_metadata["input_tokens"] == 10
    assert chunk.message.usage_metadata["output_tokens"] == 5
    assert chunk.message.usage_metadata["total_tokens"] == 15


def test_custom_stream_usage_override_permits_stream_options_while_default_blocks_it() -> None:
    adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.CUSTOM)

    default_model = adapter.create_model(
        provider_config(CompatibilityProfile.CUSTOM, stream_usage=False)
    )
    assert isinstance(default_model, ChatOpenAI)
    assert default_model.stream_usage is False
    with pytest.raises(ProviderConfigurationError) as caught:
        default_model._get_request_payload(
            [HumanMessage(content="hello")],
            stream_options={"include_usage": True},
        )
    assert caught.value.code == "unsupported_provider_parameter"

    override_model = adapter.create_model(
        provider_config(CompatibilityProfile.CUSTOM, stream_usage=True)
    )
    assert isinstance(override_model, ChatOpenAI)
    assert override_model.stream_usage is True
    payload = override_model._get_request_payload(
        [HumanMessage(content="hello")],
        stream_options={"include_usage": True},
    )
    assert payload["stream_options"] == {"include_usage": True}

    openai_adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.OPENAI)
    disabled_openai = openai_adapter.create_model(
        provider_config(CompatibilityProfile.OPENAI, stream_usage=False)
    )
    assert isinstance(disabled_openai, ChatOpenAI)
    assert disabled_openai.stream_usage is False
    assert disabled_openai._should_stream_usage() is False

    enabled_openai = openai_adapter.create_model(
        provider_config(CompatibilityProfile.OPENAI, stream_usage=True)
    )
    assert isinstance(enabled_openai, ChatOpenAI)
    assert enabled_openai.stream_usage is True
    assert enabled_openai._should_stream_usage() is True
    openai_payload = enabled_openai._get_request_payload(
        [HumanMessage(content="hello")],
        stream_options={"include_usage": True},
    )
    assert openai_payload["stream_options"] == {"include_usage": True}


def test_restore_non_json_tool_call_arguments_preserves_invalid_tool_calls_for_turn_2() -> None:
    openai_adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.OPENAI)
    mixed_persisted = PersistedMessage(
        id=2,
        user_id=9,
        conversation_id=8,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        request_message_id=1,
        turn_id=1,
        tool_calls=(
            PersistedToolCall(
                id="call_ok",
                function=ToolCallFunction(name="lookup", arguments='{"city":"杭州"}'),
            ),
            PersistedToolCall(
                id="call_bad",
                function=ToolCallFunction(name="lookup", arguments="{bad}"),
            ),
        ),
    )

    restored_mixed = openai_adapter.restore_message(mixed_persisted)
    assert isinstance(restored_mixed, AIMessage)
    assert restored_mixed.tool_calls == [
        {
            "name": "lookup",
            "args": {"city": "杭州"},
            "id": "call_ok",
            "type": "tool_call",
        }
    ]
    assert restored_mixed.invalid_tool_calls == [
        {
            "name": "lookup",
            "args": "{bad}",
            "id": "call_bad",
            "error": None,
            "type": "invalid_tool_call",
        }
    ]

    openai_model = openai_adapter.create_model(
        provider_config(CompatibilityProfile.OPENAI)
    )
    assert isinstance(openai_model, ChatOpenAI)
    payload = openai_model._get_request_payload([restored_mixed])
    wire_messages = payload["messages"]
    assert isinstance(wire_messages, list)
    wire_assistant = wire_messages[0]
    assert isinstance(wire_assistant, Mapping)
    assert wire_assistant["tool_calls"] == [
        {
            "type": "function",
            "id": "call_ok",
            "function": {"name": "lookup", "arguments": '{"city": "杭州"}'},
        },
        {
            "type": "function",
            "id": "call_bad",
            "function": {"name": "lookup", "arguments": "{bad}"},
        },
    ]

    deepseek_adapter = OpenAIChatCompletionsAdapter(CompatibilityProfile.DEEPSEEK)
    invalid_only_persisted = PersistedMessage(
        id=4,
        user_id=9,
        conversation_id=8,
        sequence_no=4,
        role=MessageRole.ASSISTANT,
        content="Let me try...",
        request_message_id=1,
        turn_id=1,
        tool_calls=(
            PersistedToolCall(
                id="call_only_bad",
                function=ToolCallFunction(name="lookup", arguments="not-json"),
            ),
        ),
        provider_state=ProviderState(
            {
                "compatibility_profile": "deepseek",
                "reasoning_content": "continuation-after-invalid",
            }
        ),
    )

    restored_deepseek = deepseek_adapter.restore_message(invalid_only_persisted)
    assert isinstance(restored_deepseek, AIMessage)
    assert restored_deepseek.tool_calls == []
    assert restored_deepseek.invalid_tool_calls == [
        {
            "name": "lookup",
            "args": "not-json",
            "id": "call_only_bad",
            "error": None,
            "type": "invalid_tool_call",
        }
    ]
    assert restored_deepseek.additional_kwargs == {
        "reasoning_content": "continuation-after-invalid"
    }
    assert deepseek_adapter.extract_provider_state(restored_deepseek) == ProviderState(
        {
            "compatibility_profile": "deepseek",
            "reasoning_content": "continuation-after-invalid",
        }
    )

    deepseek_model = deepseek_adapter.create_model(
        provider_config(CompatibilityProfile.DEEPSEEK)
    )
    assert isinstance(deepseek_model, ChatOpenAI)
    deepseek_payload = deepseek_model._get_request_payload([restored_deepseek])
    deepseek_wire = deepseek_payload["messages"]
    assert isinstance(deepseek_wire, list)
    assert isinstance(deepseek_wire[0], Mapping)
    assert deepseek_wire[0]["reasoning_content"] == "continuation-after-invalid"
    assert deepseek_wire[0]["tool_calls"] == [
        {
            "type": "function",
            "id": "call_only_bad",
            "function": {"name": "lookup", "arguments": "not-json"},
        }
    ]
