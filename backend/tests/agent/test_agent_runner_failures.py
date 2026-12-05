"""Failure, repair, private-state, and degraded-stream Runner coverage."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import override

import pytest
import pytest_asyncio
from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseToolExecutor,
    OutboundAgentEvent,
    OutboundStreamEvent,
    ProviderState,
    ToolExecutionResult,
    ToolInvocation,
    TurnTerminalSummary,
)
from backend.app.agent.middleware import AgentLimitError, AgentPersistenceError
from backend.app.agent.tools import ToolRegistry
from backend.app.db import AsyncSessionFactory
from backend.app.schemas import AgentEventType, LoopFailedData, TurnUsageResponse
from backend.tests.agent.test_agent_runner_integration import (
    InMemoryGraphPersistence,
    RecordingEventSink,
    agent_types,
    build_in_memory_runner,
    build_runner,
    create_running_loop,
    load_loop_state,
    run_middleware_graph,
)
from backend.tests.fakes.llm import (
    ScriptedFailure,
    ScriptedInvalidToolCall,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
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
    assert AgentEventType.TOOL_FAILED in agent_types(sink)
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
    assert AgentEventType.LOOP_FAILED is agent_types(sink)[-1]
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
        if isinstance(event.root, OutboundAgentEvent)
        and event.root.data.type is AgentEventType.LOOP_FAILED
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


class TestMiddlewareFailureAndLimitOrdering:
    """In-memory create_agent middleware tests for F3 failures and LimitMiddleware order."""

    @pytest_asyncio.fixture(autouse=True)
    async def clean_business_tables(self) -> AsyncIterator[None]:
        yield

    @pytest.mark.parametrize(
        ("invalid_id", "invalid_name"),
        [
            (None, "echo"),
            ("   ", "echo"),
            ("bad_no_name", None),
            ("bad_blank_name", "  "),
        ],
    )
    async def test_invalid_tool_call_missing_id_fails_instead_of_completing_with_partial_text(
        self,
        invalid_id: str | None,
        invalid_name: str | None,
    ) -> None:
        trace = ToolTrace()
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        registry.register(successful_tool(trace))
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedToolResponse(
                    message_id="malformed-call",
                    content="Let me check...",
                    calls=(),
                    invalid_calls=(
                        ScriptedInvalidToolCall(
                            id=invalid_id,
                            name=invalid_name,
                            argument_fragments=("{bad}",),
                        ),
                    ),
                ),
            )
        )
        persistence = InMemoryGraphPersistence()

        with pytest.raises(AgentPersistenceError) as exc_info:
            await run_middleware_graph(
                model=model,
                registry=registry,
                persistence=persistence,
            )

        assert exc_info.value.code == "agent_invalid_tool_call"
        assert persistence.messages == []
        assert not persistence.complete_turn_called
        assert trace.entries == []

    async def test_limit_middleware_blocks_over_limit_tool_calls_before_persistence(
        self,
    ) -> None:
        trace = ToolTrace()
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        registry.register(successful_tool(trace))
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedToolResponse(
                    message_id="over-limit-calls",
                    calls=(
                        ScriptedToolCall(
                            id="call-1",
                            name="echo",
                            argument_fragments=('{"value":"one"}',),
                        ),
                        ScriptedToolCall(
                            id="call-2",
                            name="echo",
                            argument_fragments=('{"value":"two"}',),
                        ),
                    ),
                ),
            )
        )
        persistence = InMemoryGraphPersistence()

        with pytest.raises(AgentLimitError) as exc_info:
            await run_middleware_graph(
                model=model,
                registry=registry,
                persistence=persistence,
                max_tool_calls=1,
            )

        assert exc_info.value.code == "agent_tool_call_limit"
        # LimitMiddleware.aafter_model must run BEFORE MessagePersistenceMiddleware.aafter_model
        assert persistence.messages == []
        assert not persistence.complete_turn_called
        assert trace.entries == []

    async def test_limit_middleware_counts_invalid_tool_calls_toward_limit_before_persistence(
        self,
    ) -> None:
        trace = ToolTrace()
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        registry.register(successful_tool(trace))
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedToolResponse(
                    message_id="over-limit-mixed",
                    calls=(
                        ScriptedToolCall(
                            id="call-1",
                            name="echo",
                            argument_fragments=('{"value":"one"}',),
                        ),
                    ),
                    invalid_calls=(
                        ScriptedInvalidToolCall(
                            id="bad-2",
                            name="echo",
                            argument_fragments=("{bad}",),
                        ),
                    ),
                ),
            )
        )
        persistence = InMemoryGraphPersistence()

        with pytest.raises(AgentLimitError) as exc_info:
            await run_middleware_graph(
                model=model,
                registry=registry,
                persistence=persistence,
                max_tool_calls=1,
            )

        assert exc_info.value.code == "agent_tool_call_limit"
        assert persistence.messages == []
        assert not persistence.complete_turn_called
        assert trace.entries == []


class HangingRepairPersistence(InMemoryGraphPersistence):
    """Persistence double whose fail_and_repair blocks indefinitely until cancelled."""

    def __init__(self) -> None:
        super().__init__()
        self.repair_started = asyncio.Event()

    @override
    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
        *,
        first_token_at: datetime | None = None,
    ) -> TurnTerminalSummary | None:
        del context, code, message, first_token_at
        self.repair_started.set()
        await asyncio.Event().wait()
        return None


class ExplodingRepairPersistence(InMemoryGraphPersistence):
    """Persistence double whose fail_and_repair raises an error with a secret."""

    @override
    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
        *,
        first_token_at: datetime | None = None,
    ) -> TurnTerminalSummary | None:
        del context, code, message, first_token_at
        raise RuntimeError("postgresql://pilot:secret-db-pass@127.0.0.1/pilot")


class TestAgentRunnerFailureUnit:
    """In-memory AgentRunner failure tests for F4 logs, F6 timeout, and limit order."""

    @pytest_asyncio.fixture(autouse=True)
    async def clean_business_tables(self) -> AsyncIterator[None]:
        yield

    async def test_runner_logs_redacted_fatal_error_and_sink_degradation(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=41,
            request_message_id=51,
            turn_id=61,
        )
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        sink = RecordingEventSink(
            fail_on_call=1,
            failure_message="redis://:secret-redis-pass@localhost:6379/0",
        )
        model = ScriptedStreamingChatModel(
            script=(ScriptedFailure(message="api_key=sk-1234567890"),)
        )
        persistence = InMemoryGraphPersistence()
        runner, _ = build_in_memory_runner(
            model=model,
            registry=registry,
            persistence=persistence,
            sink=sink,
        )

        with caplog.at_level(logging.WARNING, logger="backend.app.agent.runner"):
            await runner.run(context)

        assert sink.calls == 1
        assert len(persistence.fail_and_repair_calls) == 1
        assert persistence.fail_and_repair_calls[0][0] == "agent_execution_failed"

        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(warning_records) == 1
        assert getattr(warning_records[0], "conversation_id", None) == 41
        assert getattr(warning_records[0], "turn_id", None) == 61
        assert getattr(warning_records[0], "request_message_id", None) == 51
        assert getattr(warning_records[0], "exception_type", None) == "ConnectionError"

        assert len(error_records) == 1
        assert getattr(error_records[0], "conversation_id", None) == 41
        assert getattr(error_records[0], "turn_id", None) == 61
        assert getattr(error_records[0], "request_message_id", None) == 51
        assert getattr(error_records[0], "error_code", None) == "agent_execution_failed"
        assert getattr(error_records[0], "exception_type", None) == "RuntimeError"

        assert "sk-1234567890" not in caplog.text
        assert "secret-redis-pass" not in caplog.text

    async def test_runner_repair_cancelled_times_out_and_reraises_cancelled_error(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=42,
            request_message_id=52,
            turn_id=62,
        )
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        sink = BlockingEventSink()
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedTextResponse(
                    message_id="unused-cancel",
                    chunks=("unused",),
                ),
            )
        )
        persistence = HangingRepairPersistence()
        runner, _ = build_in_memory_runner(
            model=model,
            registry=registry,
            persistence=persistence,
            sink=sink,
            cancel_repair_timeout_seconds=0.05,
        )

        with caplog.at_level(logging.ERROR, logger="backend.app.agent.runner"):
            task = asyncio.create_task(runner.run(context))
            await sink.started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=1.0)

        assert persistence.repair_started.is_set()
        error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(error_records) == 1
        assert getattr(error_records[0], "conversation_id", None) == 42
        assert getattr(error_records[0], "turn_id", None) == 62
        assert getattr(error_records[0], "request_message_id", None) == 52
        assert getattr(error_records[0], "exception_type", None) == "TimeoutError"

    async def test_runner_repair_cancelled_exception_logs_and_reraises_cancelled_error(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=43,
            request_message_id=53,
            turn_id=63,
        )
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        sink = BlockingEventSink()
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedTextResponse(
                    message_id="unused-cancel-exc",
                    chunks=("unused",),
                ),
            )
        )
        persistence = ExplodingRepairPersistence()
        runner, _ = build_in_memory_runner(
            model=model,
            registry=registry,
            persistence=persistence,
            sink=sink,
            cancel_repair_timeout_seconds=0.5,
        )

        with caplog.at_level(logging.ERROR, logger="backend.app.agent.runner"):
            task = asyncio.create_task(runner.run(context))
            await sink.started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=1.0)

        error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(error_records) == 1
        assert getattr(error_records[0], "exception_type", None) == "RuntimeError"
        assert "secret-db-pass" not in caplog.text

    async def test_runner_limit_middleware_blocks_over_limit_tool_calls_before_persistence(
        self,
    ) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=44,
            request_message_id=54,
            turn_id=64,
        )
        trace = ToolTrace()
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        registry.register(successful_tool(trace))
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedToolResponse(
                    message_id="runner-over-limit",
                    calls=(
                        ScriptedToolCall(
                            id="call-1",
                            name="echo",
                            argument_fragments=('{"value":"one"}',),
                        ),
                        ScriptedToolCall(
                            id="call-2",
                            name="echo",
                            argument_fragments=('{"value":"two"}',),
                        ),
                    ),
                ),
            )
        )
        sink = RecordingEventSink()
        persistence = InMemoryGraphPersistence()
        runner, _ = build_in_memory_runner(
            model=model,
            registry=registry,
            persistence=persistence,
            sink=sink,
            max_tool_calls=1,
        )

        await runner.run(context)

        assert persistence.messages == []
        assert persistence.complete_turn_called is False
        assert trace.entries == []
        assert len(persistence.fail_and_repair_calls) == 1
        assert persistence.fail_and_repair_calls[0][0] == "agent_tool_call_limit"
        failed_events = [
            event.root.data
            for event in sink.events
            if isinstance(event.root, OutboundAgentEvent)
            and isinstance(event.root.data.data, LoopFailedData)
        ]
        assert len(failed_events) == 1
        assert failed_events[0].turn_id == "64"
        assert isinstance(failed_events[0].data, LoopFailedData)
        assert failed_events[0].data.code == "agent_tool_call_limit"
        assert all(event.root.kind != "done" for event in sink.events)

    async def test_runner_emits_cumulative_usage_on_loop_failed(self) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=45,
            request_message_id=55,
            turn_id=65,
        )
        trace = ToolTrace()
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        registry.register(successful_tool(trace))
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedToolResponse(
                    message_id="step-1-ok",
                    calls=(
                        ScriptedToolCall(
                            id="call-ok",
                            name="echo",
                            argument_fragments=('{"value":"ok"}',),
                        ),
                    ),
                    usage=ScriptedUsage(input_tokens=14, output_tokens=6),
                ),
                ScriptedFailure(message="step-2 boom"),
            )
        )
        sink = RecordingEventSink()
        persistence = InMemoryGraphPersistence()
        runner, _ = build_in_memory_runner(
            model=model,
            registry=registry,
            persistence=persistence,
            sink=sink,
        )

        await runner.run(context)

        failed_data = [
            event.root.data.data
            for event in sink.events
            if isinstance(event.root, OutboundAgentEvent)
            and isinstance(event.root.data.data, LoopFailedData)
        ]
        assert len(failed_data) == 1
        assert failed_data[0].code == "agent_execution_failed"
        assert failed_data[0].model_calls == 1
        assert failed_data[0].tool_calls == 1
        assert failed_data[0].first_token_at is not None
        assert failed_data[0].finished_at == persistence._clock_now
        assert failed_data[0].usage == TurnUsageResponse(
            input_tokens=14,
            output_tokens=6,
            total_tokens=20,
        )

    @pytest.mark.parametrize("bad_timeout", [0.0, -1.0, float("nan"), float("inf")])
    async def test_runner_rejects_non_positive_cancel_repair_timeout(
        self,
        bad_timeout: float,
    ) -> None:
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        model = ScriptedStreamingChatModel(script=())
        sink = RecordingEventSink()
        persistence = InMemoryGraphPersistence()

        with pytest.raises(ValueError, match="cancel_repair_timeout_seconds"):
            build_in_memory_runner(
                model=model,
                registry=registry,
                persistence=persistence,
                sink=sink,
                cancel_repair_timeout_seconds=bad_timeout,
            )
