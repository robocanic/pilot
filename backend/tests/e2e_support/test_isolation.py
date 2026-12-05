"""Production wiring must never register browser-test control routes."""

import asyncio

import pytest
from backend.app.common.config import Settings
from backend.app.main import create_app
from backend.tests.e2e_support.app import BarrierStreamingChatModel, E2EScenarioState
from backend.tests.fakes.llm import (
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
)
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)


def _build_e2e_model() -> tuple[E2EScenarioState, BarrierStreamingChatModel]:
    scenario = E2EScenarioState()
    model = BarrierStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="e2e-tool-response",
                calls=(
                    ScriptedToolCall(
                        id="call-e2e-echo",
                        name="echo",
                        argument_fragments=('{"value":', '"browser"}'),
                    ),
                ),
                usage=ScriptedUsage(input_tokens=10, output_tokens=5),
            ),
            ScriptedTextResponse(
                message_id="e2e-final-response",
                chunks=("Final answer ", "after refresh."),
                usage=ScriptedUsage(input_tokens=15, output_tokens=8),
            ),
        ),
        scenario=scenario,
    )
    scenario.model = model
    return scenario, model


def test_production_app_has_no_e2e_control_route(settings: Settings) -> None:
    application = create_app(settings)

    registered_paths = {
        path
        for route in application.routes
        if isinstance((path := getattr(route, "path", None)), str)
    }

    assert not any(path.startswith("/_test") for path in registered_paths)


@pytest.mark.asyncio
async def test_e2e_model_routes_multi_step_and_back_to_back_usage() -> None:
    scenario, model = _build_e2e_model()
    step1_chunks = [
        chunk
        async for chunk in model._astream([HumanMessage(content="multi-step-usage")])
    ]
    assert isinstance(step1_chunks[-1].message, AIMessageChunk)
    assert step1_chunks[-1].message.usage_metadata == {
        "input_tokens": 100,
        "output_tokens": 20,
        "total_tokens": 120,
    }

    step2_messages: list[BaseMessage] = [
        HumanMessage(content="multi-step-usage"),
        AIMessage(content=""),
        ToolMessage(content='{"echo":"turn1"}', tool_call_id="call-e2e-multi-1"),
    ]
    collected_step2: list[str] = []
    step2_usage: object = None

    async def consume_step2() -> None:
        nonlocal step2_usage
        async for chunk in model._astream(step2_messages):
            if isinstance(chunk.message.content, str):
                collected_step2.append(chunk.message.content)
            if (
                isinstance(chunk.message, AIMessageChunk)
                and chunk.message.usage_metadata is not None
            ):
                step2_usage = chunk.message.usage_metadata

    task = asyncio.create_task(consume_step2())
    await asyncio.wait_for(scenario.final_chunk_paused.wait(), timeout=2.0)
    assert collected_step2 == ["Turn 1 complete: "]
    assert step2_usage is None

    scenario.release_final_chunk.set()
    await asyncio.wait_for(task, timeout=2.0)
    assert "".join(collected_step2) == "Turn 1 complete: step two done."
    assert step2_usage == {
        "input_tokens": 150,
        "output_tokens": 30,
        "total_tokens": 180,
    }

    turn2_chunks = [
        chunk
        async for chunk in model._astream(
            [*step2_messages, AIMessage(content="Turn 1"), HumanMessage(content="turn-two-usage")]
        )
    ]
    assert "".join(
        c.message.content
        for c in turn2_chunks
        if isinstance(c.message.content, str)
    ) == "Turn 2 immediate reply."
    assert isinstance(turn2_chunks[-1].message, AIMessageChunk)
    assert turn2_chunks[-1].message.usage_metadata == {
        "input_tokens": 80,
        "output_tokens": 40,
        "total_tokens": 120,
    }

    scenario.reset()
    assert model.call_count == 0
    assert not scenario.final_chunk_paused.is_set()
    assert not scenario.release_final_chunk.is_set()


@pytest.mark.asyncio
async def test_e2e_model_routes_failure_recovery_and_null_usage() -> None:
    _, model = _build_e2e_model()

    with pytest.raises(RuntimeError, match="scripted e2e failure"):
        _ = [
            chunk
            async for chunk in model._astream([HumanMessage(content="trigger-failure")])
        ]

    recovered_chunks = [
        chunk
        async for chunk in model._astream(
            [
                HumanMessage(content="trigger-failure"),
                HumanMessage(content="turn-after-failure"),
            ]
        )
    ]
    assert "".join(
        c.message.content
        for c in recovered_chunks
        if isinstance(c.message.content, str)
    ) == "Recovered successfully."
    assert isinstance(recovered_chunks[-1].message, AIMessageChunk)
    assert recovered_chunks[-1].message.usage_metadata == {
        "input_tokens": 45,
        "output_tokens": 15,
        "total_tokens": 60,
    }

    no_usage_chunks = [
        chunk
        async for chunk in model._astream([HumanMessage(content="no-usage")])
    ]
    assert "".join(
        c.message.content
        for c in no_usage_chunks
        if isinstance(c.message.content, str)
    ) == "Reply without usage metadata."
    assert all(
        isinstance(c.message, AIMessageChunk) and c.message.usage_metadata is None
        for c in no_usage_chunks
    )
