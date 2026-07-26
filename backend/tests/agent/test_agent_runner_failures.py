"""Failure, repair, private-state, and degraded-stream Runner coverage."""

from __future__ import annotations

import asyncio
from typing import override

import pytest
from backend.app.agent import (
    BaseAgentEventSink,
    BaseToolExecutor,
    OutboundHarnessEvent,
    OutboundStreamEvent,
    ProviderState,
    ToolExecutionResult,
    ToolInvocation,
)
from backend.app.agent.tools import ToolRegistry
from backend.app.db import AsyncSessionFactory
from backend.app.schemas import HarnessEventType
from backend.tests.agent.test_agent_runner_integration import (
    RecordingEventSink,
    build_runner,
    create_running_loop,
    harness_types,
    load_loop_state,
)
from backend.tests.fakes.llm import (
    ScriptedFailure,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
)
from backend.tests.fakes.tools import ToolTrace, successful_tool
from backend.tests.integration.db.conftest import (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)

_DATABASE_FIXTURES = (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)
pytestmark = pytest.mark.asyncio


class FatalToolExecutor(BaseToolExecutor):
    @override
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        del invocation
        raise RuntimeError("private fatal executor failure")


class BlockingEventSink(BaseAgentEventSink):
    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def append(self, event: OutboundStreamEvent) -> str:
        del event
        self.started.set()
        await asyncio.Event().wait()
        raise AssertionError("the blocking sink must be cancelled")


async def test_recoverable_invalid_arguments_persist_error_and_continue(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="invalid-arguments",
                calls=(
                    ScriptedToolCall(
                        id="call-invalid",
                        name="echo",
                        argument_fragments=("{}",),
                    ),
                ),
            ),
            ScriptedTextResponse(
                message_id="recovered-final",
                chunks=("Recovered",),
            ),
        )
    )
    sink = RecordingEventSink()
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
    )

    await runner.run(context)

    status, messages = await load_loop_state(session_factory, context)
    assert status == "idle"
    tool_message = messages[2]
    assert tool_message.content is not None
    assert "tool_invalid_arguments" in tool_message.content
    assert trace.entries == []
    assert HarnessEventType.TOOL_FAILED in harness_types(sink)
    assert sink.events[-1].root.kind == "done"


async def test_second_model_failure_preserves_completed_history_without_done(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="tool-before-failure",
                calls=(
                    ScriptedToolCall(
                        id="call-before-failure",
                        name="echo",
                        argument_fragments=('{"value":"saved"}',),
                    ),
                ),
            ),
            ScriptedFailure(message="private provider exception"),
        )
    )
    sink = RecordingEventSink()
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
    )

    await runner.run(context)

    status, messages = await load_loop_state(session_factory, context)
    assert status == "failed"
    assert [message.role.value for message in messages] == [
        "user",
        "assistant",
        "tool",
    ]
    assert HarnessEventType.LOOP_FAILED is harness_types(sink)[-1]
    assert all(event.root.kind != "done" for event in sink.events)
    assert "private provider exception" not in "".join(
        event.model_dump_json() for event in sink.events
    )


async def test_fatal_tool_error_repairs_only_unmatched_call(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="fatal-tool-message",
                calls=(
                    ScriptedToolCall(
                        id="call-fatal",
                        name="echo",
                        argument_fragments=('{"value":"never"}',),
                    ),
                ),
            ),
        )
    )
    sink = RecordingEventSink()
    runner, adapter = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
        tool_executor=FatalToolExecutor(),
    )
    del adapter

    await runner.run(context)

    status, messages = await load_loop_state(session_factory, context)
    assert status == "failed"
    assert [message.role.value for message in messages] == [
        "user",
        "assistant",
        "tool",
    ]
    repaired = messages[-1]
    assert repaired.tool_call_id == "call-fatal"
    assert repaired.content is not None
    assert "tool_not_executed" in repaired.content


async def test_event_sink_failure_is_one_way_degraded_but_postgres_completes(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="degraded-tool",
                calls=(
                    ScriptedToolCall(
                        id="call-degraded",
                        name="echo",
                        argument_fragments=('{"value":"persist"}',),
                    ),
                ),
            ),
            ScriptedTextResponse(
                message_id="degraded-final",
                chunks=("Stored",),
            ),
        )
    )
    sink = RecordingEventSink(fail_on_call=2)
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
    )

    await runner.run(context)

    status, messages = await load_loop_state(session_factory, context)
    assert status == "idle"
    assert len(messages) == 4
    assert sink.calls == 2
    assert len(sink.events) == 1


async def test_provider_state_is_persisted_but_never_emitted(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    private_state = ProviderState(root={"continuation": "private-value"})
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="private-state-tool",
                calls=(
                    ScriptedToolCall(
                        id="call-private",
                        name="echo",
                        argument_fragments=('{"value":"state"}',),
                    ),
                ),
                provider_state=private_state,
            ),
            ScriptedTextResponse(
                message_id="private-state-final",
                chunks=("Complete",),
            ),
        )
    )
    sink = RecordingEventSink()
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
    )

    await runner.run(context)

    _, messages = await load_loop_state(session_factory, context)
    assert messages[1].provider_state == private_state
    assert "private-value" not in "".join(
        event.model_dump_json() for event in sink.events
    )
    second_call_messages = model.observed_messages[1]
    assert any(
        getattr(message, "additional_kwargs", {}).get("provider_state")
        == private_state.root
        for message in second_call_messages
    )


async def test_model_call_limit_fails_after_persisted_tool_result(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="limited-tool",
                calls=(
                    ScriptedToolCall(
                        id="call-limited",
                        name="echo",
                        argument_fragments=('{"value":"saved"}',),
                    ),
                ),
            ),
            ScriptedTextResponse(
                message_id="must-not-run",
                chunks=("Unexpected",),
            ),
        )
    )
    sink = RecordingEventSink()
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
        max_model_calls=1,
    )

    await runner.run(context)

    status, messages = await load_loop_state(session_factory, context)
    assert status == "failed"
    assert len(messages) == 3
    loop_failed = [
        event.root.data
        for event in sink.events
        if isinstance(event.root, OutboundHarnessEvent)
        and event.root.data.type is HarnessEventType.LOOP_FAILED
    ]
    assert len(loop_failed) == 1
    assert loop_failed[0].data.code == "agent_model_call_limit"


async def test_cancellation_during_loop_started_sink_repairs_then_propagates(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedTextResponse(
                message_id="cancelled-before-model",
                chunks=("unused",),
            ),
        )
    )
    sink = BlockingEventSink()
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
    )

    task = asyncio.create_task(runner.run(context))
    await sink.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    status, messages = await load_loop_state(session_factory, context)
    assert status == "failed"
    assert len(messages) == 1
