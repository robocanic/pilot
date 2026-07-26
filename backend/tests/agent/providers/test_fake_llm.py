"""Reusable scripted model and explicit fake adapter tests."""

import pytest
from backend.app.agent import (
    CompatibilityProfile,
    ProviderConfig,
    ProviderName,
    ProviderState,
)
from backend.tests.fakes.llm import (
    FakeChatModelAdapter,
    ScriptedFailure,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
)
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.messages.utils import message_chunk_to_message


def provider_config(profile: CompatibilityProfile) -> ProviderConfig:
    return ProviderConfig.model_validate(
        {
            "provider": ProviderName.OPENAI_CHAT_COMPLETIONS,
            "compatibility_profile": profile,
            "model": "fake-model",
            "base_url": "https://example.invalid/v1",
            "api_key": "fake-placeholder",
            "request_timeout_seconds": 10,
            "max_retries": 0,
        }
    )


@pytest.mark.asyncio
async def test_fake_streams_tool_arguments_text_usage_and_reasoning() -> None:
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="fake-call-1",
                calls=(
                    ScriptedToolCall(
                        id="call_1",
                        name="lookup",
                        argument_fragments=('{"city":"杭', '州"}'),
                    ),
                ),
                reasoning_content="continuation",
                provider_state=ProviderState({"opaque_token": "server-only"}),
                usage=ScriptedUsage(input_tokens=4, output_tokens=2),
            ),
            ScriptedTextResponse(
                message_id="fake-call-2",
                chunks=("all ", "done"),
                usage=ScriptedUsage(input_tokens=8, output_tokens=2),
            ),
        )
    )
    adapter = FakeChatModelAdapter(model, CompatibilityProfile.DEEPSEEK)
    assert adapter.create_model(
        provider_config(CompatibilityProfile.DEEPSEEK)
    ) is model

    first_chunks = [
        chunk
        async for chunk in model.astream([HumanMessage(content="run tool")])
    ]
    second_chunks = [
        chunk
        async for chunk in model.astream([HumanMessage(content="finish")])
    ]

    assert all(isinstance(chunk, AIMessageChunk) for chunk in first_chunks)
    first_complete = first_chunks[0]
    for chunk in first_chunks[1:]:
        first_complete += chunk
    assert first_complete.tool_calls[0]["args"] == {"city": "杭州"}
    assert first_complete.additional_kwargs["reasoning_content"] == "continuation"
    assert first_complete.additional_kwargs["provider_state"] == {
        "opaque_token": "server-only"
    }
    complete_message = message_chunk_to_message(first_complete)
    assert isinstance(complete_message, AIMessage)
    state = adapter.extract_provider_state(complete_message)
    assert state == ProviderState({"opaque_token": "server-only"})
    assert first_complete.usage_metadata == {
        "input_tokens": 4,
        "output_tokens": 2,
        "total_tokens": 6,
    }
    assert "".join(str(chunk.content) for chunk in second_chunks) == "all done"
    assert model.call_count == 2
    assert len(model.observed_messages) == 2


@pytest.mark.asyncio
async def test_fake_injects_scripted_exception_without_network() -> None:
    model = ScriptedStreamingChatModel(
        script=(ScriptedFailure(message="controlled failure"),)
    )

    with pytest.raises(RuntimeError, match="controlled failure"):
        async for _ in model.astream([HumanMessage(content="fail")]):
            pass
