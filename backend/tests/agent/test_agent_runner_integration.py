"""Real-PostgreSQL integration coverage for the Phase 1 Agent Runner."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime
from typing import override
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.agent import (
    AgentExecutionContext,
    AgentStatus,
    BaseAgentEventSink,
    BaseAgentEventSinkFactory,
    BaseMessagePersistence,
    BaseToolExecutor,
    CompatibilityProfile,
    InternalAgentEvent,
    InternalMessagePersisted,
    InternalToolCompleted,
    InternalToolFailed,
    InternalToolStarted,
    MessageRole,
    OutboundAgentEvent,
    OutboundChatCompletion,
    OutboundDone,
    OutboundStreamEvent,
    PersistedMessage,
    ProviderConfig,
    ProviderName,
    ToolExecutionResult,
    ToolInvocation,
    TurnStatus,
    TurnTerminalSummary,
    TurnUsage,
    build_context,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.middleware import (
    LimitMiddleware,
    MessagePersistenceMiddleware,
    ModelCompletionTracker,
    RepositoryMessagePersistence,
    ToolExecutionMiddleware,
)
from backend.app.agent.middleware.message_persistence import _persisted_tool_calls
from backend.app.agent.providers import OpenAIChatCompletionsAdapter
from backend.app.agent.runner import AgentRunner, BaseClock
from backend.app.agent.tools import ParallelToolCoordinator, ToolRegistry
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRecord,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateTurn,
    CreateUserMessage,
    MessageRecord,
    MessageRepository,
    TurnRecord,
    TurnRepository,
    UserRepository,
    session_scope,
)
from backend.app.schemas import (
    AgentEventType,
    FinishReason,
    LoopCompletedData,
    MessagePersistedData,
    ToolFailedData,
    TurnUsageResponse,
)
from backend.tests.agent.fixtures.contract_trace import SequenceCompletionIdFactory
from backend.tests.fakes.llm import (
    FakeChatModelAdapter,
    ScriptedInvalidToolCall,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
)
from backend.tests.fakes.tools import ToolTrace, barrier_tool, successful_tool
from backend.tests.integration.db.conftest import (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)
from backend.tests.support.users import ensure_test_user
from langchain.agents.middleware.types import InputAgentState
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolCall,
    ToolMessage,
)
from pydantic import AnyHttpUrl, SecretStr

_DATABASE_FIXTURES = (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)
pytestmark = pytest.mark.asyncio


class RecordingEventSink(BaseAgentEventSink):
    """Test-only deterministic sink with optional Nth-call failure."""

    def __init__(
        self,
        *,
        fail_on_call: int | None = None,
        failure_message: str = "private scripted EventSink failure",
        on_append: Callable[[OutboundStreamEvent], None] | None = None,
    ) -> None:
        self.events: list[OutboundStreamEvent] = []
        self.calls = 0
        self.fail_on_call = fail_on_call
        self.failure_message = failure_message
        self._on_append = on_append

    async def append(self, event: OutboundStreamEvent) -> str:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise ConnectionError(self.failure_message)
        self.events.append(event)
        if self._on_append is not None:
            self._on_append(event)
        return f"{self.calls}-0"


class StaticEventSinkFactory(BaseAgentEventSinkFactory):
    """Test-only sink factory recording each requested execution context."""

    def __init__(self, sink: BaseAgentEventSink) -> None:
        self._sink = sink
        self.contexts: list[AgentExecutionContext] = []

    @override
    def for_context(
        self,
        context: AgentExecutionContext,
    ) -> BaseAgentEventSink:
        self.contexts.append(context)
        return self._sink


class FixedClock(BaseClock):
    def __init__(
        self,
        instant: datetime = datetime(2026, 7, 26, 12, 0, tzinfo=UTC),
    ) -> None:
        self._instant = instant

    def now(self) -> datetime:
        return self._instant


class BarrierRepositoryPersistence(RepositoryMessagePersistence):
    """Pause the first Tool result commit to prove persistence remains ordered."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        adapter: FakeChatModelAdapter,
        *,
        first_persist_started: asyncio.Event,
        release_first_persist: asyncio.Event,
    ) -> None:
        super().__init__(session_factory, adapter)
        self._first_persist_started = first_persist_started
        self._release_first_persist = release_first_persist

    @override
    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        if invocation.index == 0:
            self._first_persist_started.set()
            await self._release_first_persist.wait()
        return await super().persist_tool_result(invocation, result)


def provider_config() -> ProviderConfig:
    return ProviderConfig(
        provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
        compatibility_profile=CompatibilityProfile.CUSTOM,
        model="scripted-test-model",
        base_url=AnyHttpUrl("https://example.invalid/v1"),
        api_key=SecretStr("test-only-placeholder"),
        request_timeout_seconds=30,
        max_retries=0,
    )


async def create_running_loop(
    session_factory: AsyncSessionFactory,
    *,
    user_id: int = 1,
) -> AgentExecutionContext:
    async with session_scope(session_factory) as session:
        users = UserRepository(session)
        conversations = ConversationRepository(session)
        await ensure_test_user(session, user_id=user_id, display_name="Runner User")
        conversation = await conversations.create_for_user(
            user_id,
            CreateConversation(title="Runner integration"),
        )
    async with session_scope(session_factory) as session:
        users = UserRepository(session)
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        assert await users.lock_normal_by_id(user_id) is not None
        assert (
            await conversations.lock_normal_for_user(user_id, conversation.id)
            is not None
        )
        request = await messages.create_user(
            user_id,
            conversation.id,
            CreateUserMessage(
                sequence_no=1,
                content="Run the scripted tool.",
                client_message_id=uuid4(),
            ),
        )
        turn = await turns.create_running(
            user_id,
            conversation.id,
            CreateTurn(
                turn_no=1,
                request_message_id=request.id,
                provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
                model="scripted-test-model",
            ),
        )
        assert await conversations.mark_running(user_id, conversation.id) is not None
    return AgentExecutionContext(
        user_id=user_id,
        conversation_id=conversation.id,
        request_message_id=request.id,
        turn_id=turn.id,
    )


def build_runner(
    session_factory: AsyncSessionFactory,
    *,
    model: ScriptedStreamingChatModel,
    registry: ToolRegistry,
    sink: BaseAgentEventSink,
    event_sink_factory: BaseAgentEventSinkFactory | None = None,
    completion_ids: tuple[str, ...] = ("completion-1", "completion-2"),
    max_model_calls: int = 4,
    max_tool_calls: int = 8,
    cancel_repair_timeout_seconds: float = 5.0,
    clock: BaseClock | None = None,
    tool_executor: BaseToolExecutor | None = None,
    adapter: FakeChatModelAdapter | None = None,
    persistence: BaseMessagePersistence | None = None,
) -> tuple[AgentRunner, FakeChatModelAdapter]:
    selected_adapter = adapter or FakeChatModelAdapter(model)
    selected_persistence = persistence or RepositoryMessagePersistence(
        session_factory,
        selected_adapter,
    )
    runner = AgentRunner(
        provider_adapter=selected_adapter,
        provider_config=provider_config(),
        persistence=selected_persistence,
        tool_registry=registry,
        tool_executor=tool_executor or registry.executor,
        event_sink_factory=event_sink_factory or StaticEventSinkFactory(sink),
        completion_id_factory=SequenceCompletionIdFactory(completion_ids),
        clock=clock or FixedClock(),
        agent_factory=AgentFactory(),
        system_prompt="Follow the scripted test.",
        context_message_limit=100,
        max_model_calls=max_model_calls,
        max_tool_calls=max_tool_calls,
        cancel_repair_timeout_seconds=cancel_repair_timeout_seconds,
    )
    return runner, selected_adapter


async def load_loop_state(
    session_factory: AsyncSessionFactory,
    context: AgentExecutionContext,
) -> tuple[str, tuple[MessageRecord, ...]]:
    async with session_scope(session_factory) as session:
        conversation = await ConversationRepository(session).get_normal_for_user(
            context.user_id,
            context.conversation_id,
        )
        assert conversation is not None
        messages = await MessageRepository(session).list_normal_for_conversation(
            context.user_id,
            context.conversation_id,
            sequence_cursor=None,
            limit=100,
        )
    return conversation.agent_status.value, tuple(messages)


def agent_types(sink: RecordingEventSink) -> tuple[AgentEventType, ...]:
    types: list[AgentEventType] = []
    for event in sink.events:
        if isinstance(event.root, OutboundAgentEvent):
            types.append(event.root.data.type)
    return tuple(types)


async def test_runner_persists_complete_tool_loop_in_order(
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
                message_id="model-tool-message",
                calls=(
                    ScriptedToolCall(
                        id="call-echo",
                        name="echo",
                        argument_fragments=('{"value":', '"hello"}'),
                    ),
                ),
            ),
            ScriptedTextResponse(
                message_id="model-final-message",
                chunks=("All ", "done."),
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
    assert [message.role.value for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert [message.sequence_no for message in messages] == [1, 2, 3, 4]
    assert trace.entries == ["echo:hello"]
    assert model.call_count == 2
    assert agent_types(sink) == (
        AgentEventType.LOOP_STARTED,
        AgentEventType.MESSAGE_PERSISTED,
        AgentEventType.TOOL_STARTED,
        AgentEventType.MESSAGE_PERSISTED,
        AgentEventType.TOOL_COMPLETED,
        AgentEventType.MESSAGE_PERSISTED,
        AgentEventType.LOOP_COMPLETED,
    )
    assert sink.events[-1].root.kind == "done"
    streamed_text = [
        choice.delta.content
        for event in sink.events
        if event.root.kind == "chat_completion"
        for choice in event.root.data.choices
        if choice.delta.content is not None
    ]
    assert streamed_text == ["All ", "done."]
    turn_record = await _load_turn(session_factory, context)
    completed_envelope = next(
        event.root.data
        for event in sink.events
        if isinstance(event.root, OutboundAgentEvent)
        and event.root.data.type is AgentEventType.LOOP_COMPLETED
    )
    assert isinstance(completed_envelope.data, LoopCompletedData)
    assert completed_envelope.data.model_calls == 2
    assert completed_envelope.data.tool_calls == 1
    assert completed_envelope.data.finished_at == turn_record.finished_at
    assert completed_envelope.data.first_token_at == turn_record.first_token_at
    persisted_payloads = [
        event.root.data.data
        for event in sink.events
        if isinstance(event.root, OutboundAgentEvent)
        and isinstance(event.root.data.data, MessagePersistedData)
    ]
    assert [p.message.created_at for p in persisted_payloads] == [
        m.created_at for m in messages[1:]
    ]


async def test_multiple_tools_execute_in_parallel_and_commit_in_index_order(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    trace = ToolTrace()
    slow_started = asyncio.Event()
    fast_started = asyncio.Event()
    release_slow = asyncio.Event()
    slow_persist_started = asyncio.Event()
    release_slow_persist = asyncio.Event()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(
        barrier_tool(
            trace,
            name="slow",
            started=slow_started,
            release=release_slow,
        )
    )
    registry.register(
        barrier_tool(
            trace,
            name="fast",
            started=fast_started,
        )
    )
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="multi-tool-message",
                calls=(
                    ScriptedToolCall(
                        id="call-slow",
                        name="slow",
                        argument_fragments=('{"value":"one"}',),
                    ),
                    ScriptedToolCall(
                        id="call-fast",
                        name="fast",
                        argument_fragments=('{"value":"two"}',),
                    ),
                ),
            ),
            ScriptedTextResponse(
                message_id="multi-tool-final",
                chunks=("Finished",),
            ),
        )
    )
    sink = RecordingEventSink()
    adapter = FakeChatModelAdapter(model)
    persistence = BarrierRepositoryPersistence(
        session_factory,
        adapter,
        first_persist_started=slow_persist_started,
        release_first_persist=release_slow_persist,
    )
    runner, _ = build_runner(
        session_factory,
        model=model,
        registry=registry,
        sink=sink,
        adapter=adapter,
        persistence=persistence,
    )

    async with asyncio.TaskGroup() as tasks:
        run_task = tasks.create_task(runner.run(context))
        await slow_started.wait()
        await fast_started.wait()
        assert "fast:end" in trace.entries
        assert "slow:end" not in trace.entries
        assert not slow_persist_started.is_set()
        release_slow.set()
        await slow_persist_started.wait()
        release_slow_persist.set()
    await run_task

    assert trace.entries.index("fast:end") < trace.entries.index("slow:end")
    _, messages = await load_loop_state(session_factory, context)
    assert [message.tool_call_id for message in messages if message.role.value == "tool"] == [
        "call-slow",
        "call-fast",
    ]
    tool_lifecycle = [
        (event.root.data.type, getattr(event.root.data.data, "tool_call_id", None))
        for event in sink.events
        if isinstance(event.root, OutboundAgentEvent)
        and event.root.data.type
        in {
            AgentEventType.TOOL_STARTED,
            AgentEventType.TOOL_COMPLETED,
        }
    ]
    assert {tool_call_id for event_type, tool_call_id in tool_lifecycle[:2]} == {
        "call-slow",
        "call-fast",
    }
    assert all(
        event_type is AgentEventType.TOOL_STARTED
        for event_type, _ in tool_lifecycle[:2]
    )
    assert tool_lifecycle[2:] == [
        (AgentEventType.TOOL_COMPLETED, "call-slow"),
        (AgentEventType.TOOL_COMPLETED, "call-fast"),
    ]


async def _load_conversation(
    session_factory: AsyncSessionFactory,
    ctx: AgentExecutionContext,
) -> ConversationRecord:
    async with session_scope(session_factory) as session:
        record = await ConversationRepository(session).get_normal_for_user(
            ctx.user_id,
            ctx.conversation_id,
        )
        assert record is not None
        return record


async def _load_turn(
    session_factory: AsyncSessionFactory,
    ctx: AgentExecutionContext,
) -> TurnRecord:
    async with session_scope(session_factory) as session:
        record = await TurnRepository(session).get_normal_for_user(
            ctx.user_id,
            ctx.conversation_id,
            ctx.turn_id,
        )
        assert record is not None
        return record


async def test_repository_persistence_decouples_final_message_from_complete_turn(
    session_factory: AsyncSessionFactory,
) -> None:
    ctx = await create_running_loop(session_factory)
    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    persistence = RepositoryMessagePersistence(session_factory, adapter)
    t1 = datetime(2026, 7, 26, 12, 0, 1, tzinfo=UTC)
    final_ai_msg = AIMessage(id="final-1", content="Final answer.")

    persisted, usage = await persistence.persist_assistant(
        ctx,
        final_ai_msg,
        "chatcmpl_1",
        first_token_at=t1,
        step_usage=TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15),
    )

    assert persisted.turn_id == ctx.turn_id
    assert persisted.created_at is not None
    assert usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    # Conversation & Turn must STILL be running until complete_turn is called
    assert (await _load_conversation(session_factory, ctx)).agent_status is AgentStatus.RUNNING
    running_turn = await _load_turn(session_factory, ctx)
    assert running_turn.turn_status is TurnStatus.RUNNING
    assert running_turn.model_calls == 1
    assert running_turn.first_token_at == t1

    t_finished = datetime(2026, 7, 26, 12, 0, 5, tzinfo=UTC)
    terminal_summary = await persistence.complete_turn(
        ctx,
        final_message_id=persisted.id,
        first_token_at=t1,
        finished_at=t_finished,
    )

    assert terminal_summary == TurnTerminalSummary(
        turn_status=TurnStatus.COMPLETED,
        final_message_id=persisted.id,
        model_calls=1,
        tool_calls=0,
        usage=usage,
        first_token_at=t1,
        finished_at=t_finished,
    )
    assert (await _load_conversation(session_factory, ctx)).agent_status is AgentStatus.IDLE
    completed_turn = await _load_turn(session_factory, ctx)
    assert completed_turn.turn_status is TurnStatus.COMPLETED
    assert completed_turn.final_message_id == persisted.id
    assert completed_turn.finished_at == t_finished


async def test_repository_persistence_tool_call_and_fail_and_repair(
    session_factory: AsyncSessionFactory,
) -> None:
    ctx = await create_running_loop(session_factory)
    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    persistence = RepositoryMessagePersistence(session_factory, adapter)
    t1 = datetime(2026, 7, 26, 12, 0, 1, tzinfo=UTC)
    tool_ai_msg = AIMessage(
        id="step-1",
        content="",
        tool_calls=[
            ToolCall(id="call-done", name="echo", args={"value": "ok"}, type="tool_call"),
            ToolCall(id="call-dangling", name="echo", args={"value": "pending"}, type="tool_call"),
        ],
    )

    persisted_assistant, step_usage = await persistence.persist_assistant(
        ctx,
        tool_ai_msg,
        "chatcmpl_step1",
        first_token_at=t1,
        step_usage=TurnUsage(input_tokens=20, output_tokens=10, total_tokens=30),
    )
    assert persisted_assistant.turn_id == ctx.turn_id
    assert step_usage == TurnUsage(input_tokens=20, output_tokens=10, total_tokens=30)

    persisted_tool = await persistence.persist_tool_result(
        ToolInvocation(
            tool_call_id="call-done",
            name="echo",
            arguments='{"value":"ok"}',
            index=0,
            context=ctx,
        ),
        ToolExecutionResult(success=True, content='{"echo":"ok"}'),
    )
    assert persisted_tool.turn_id == ctx.turn_id
    assert persisted_tool.created_at is not None
    assert (await _load_turn(session_factory, ctx)).tool_calls == 1

    failed_summary = await persistence.fail_and_repair(
        ctx,
        "agent_internal_error",
        "Something failed mid-turn.",
        first_token_at=t1,
    )

    assert failed_summary is not None
    assert failed_summary.turn_status is TurnStatus.FAILED
    assert failed_summary.model_calls == 1
    assert failed_summary.tool_calls == 1
    assert failed_summary.first_token_at == t1
    assert failed_summary.error_code == "agent_internal_error"
    assert failed_summary.error_message == "Something failed mid-turn."
    assert failed_summary.usage == TurnUsage(input_tokens=20, output_tokens=10, total_tokens=30)
    conv = await _load_conversation(session_factory, ctx)
    assert conv.agent_status is AgentStatus.FAILED
    assert conv.last_error_code == "agent_internal_error"
    turn = await _load_turn(session_factory, ctx)
    assert turn.turn_status is TurnStatus.FAILED
    assert turn.error_code == "agent_internal_error"
    assert turn.finished_at == failed_summary.finished_at

    _, all_messages = await load_loop_state(session_factory, ctx)
    tool_messages = [m for m in all_messages if m.role.value == "tool"]
    assert [m.tool_call_id for m in tool_messages] == ["call-done", "call-dangling"]
    assert all(m.turn_id == ctx.turn_id for m in tool_messages)


async def test_fail_and_repair_is_noop_for_already_completed_turn(
    session_factory: AsyncSessionFactory,
) -> None:
    ctx_turn_1 = await create_running_loop(session_factory)
    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    persistence = RepositoryMessagePersistence(session_factory, adapter)
    t1 = datetime(2026, 7, 26, 12, 0, 1, tzinfo=UTC)

    persisted_final, _ = await persistence.persist_assistant(
        ctx_turn_1,
        AIMessage(id="turn-1-final", content="Turn 1 done."),
        "chatcmpl_turn1",
        first_token_at=t1,
        step_usage=TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15),
    )
    await persistence.complete_turn(
        ctx_turn_1,
        final_message_id=persisted_final.id,
        first_token_at=t1,
    )

    # Case 1: stale fail_and_repair arrives while Conversation is already IDLE.
    stale_idle_result = await persistence.fail_and_repair(
        ctx_turn_1,
        "agent_cancelled",
        "Stale cancel after completion.",
        first_token_at=t1,
    )
    assert stale_idle_result is None
    conv_after_idle = await _load_conversation(session_factory, ctx_turn_1)
    assert conv_after_idle.agent_status is AgentStatus.IDLE
    assert conv_after_idle.last_error_code is None
    assert conv_after_idle.last_error_message is None
    turn_1_after_idle = await _load_turn(session_factory, ctx_turn_1)
    assert turn_1_after_idle.turn_status is TurnStatus.COMPLETED
    assert turn_1_after_idle.final_message_id == persisted_final.id
    assert turn_1_after_idle.error_code is None

    # Case 2: Turn 2 is now RUNNING; stale fail_and_repair for Turn 1 must not clobber it.
    async with session_scope(session_factory) as session:
        users = UserRepository(session)
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        assert await users.lock_normal_by_id(ctx_turn_1.user_id) is not None
        assert (
            await conversations.lock_normal_for_user(
                ctx_turn_1.user_id,
                ctx_turn_1.conversation_id,
            )
            is not None
        )
        turn_2_request = await messages.create_user(
            ctx_turn_1.user_id,
            ctx_turn_1.conversation_id,
            CreateUserMessage(
                sequence_no=3,
                content="Turn 2 follow-up",
                client_message_id=uuid4(),
            ),
        )
        turn_2 = await turns.create_running(
            ctx_turn_1.user_id,
            ctx_turn_1.conversation_id,
            CreateTurn(
                turn_no=2,
                request_message_id=turn_2_request.id,
                provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
                model="scripted-test-model",
            ),
        )
        assert (
            await conversations.mark_running(
                ctx_turn_1.user_id,
                ctx_turn_1.conversation_id,
            )
            is not None
        )

    ctx_turn_2 = AgentExecutionContext(
        user_id=ctx_turn_1.user_id,
        conversation_id=ctx_turn_1.conversation_id,
        request_message_id=turn_2_request.id,
        turn_id=turn_2.id,
    )
    stale_running_result = await persistence.fail_and_repair(
        ctx_turn_1,
        "agent_cancelled",
        "Stale cancel while Turn 2 runs.",
        first_token_at=t1,
    )
    assert stale_running_result is None
    conv_after_turn_2 = await _load_conversation(session_factory, ctx_turn_2)
    assert conv_after_turn_2.agent_status is AgentStatus.RUNNING
    assert conv_after_turn_2.last_error_code is None
    turn_1_after_turn_2 = await _load_turn(session_factory, ctx_turn_1)
    assert turn_1_after_turn_2.turn_status is TurnStatus.COMPLETED
    turn_2_after = await _load_turn(session_factory, ctx_turn_2)
    assert turn_2_after.turn_status is TurnStatus.RUNNING
    _, messages_after = await load_loop_state(session_factory, ctx_turn_2)
    assert [m.role.value for m in messages_after] == ["user", "assistant", "user"]


async def test_repository_persistence_load_context_uses_active_window(
    session_factory: AsyncSessionFactory,
) -> None:
    ctx_initial = await create_running_loop(session_factory)
    async with session_scope(session_factory) as session:
        users = UserRepository(session)
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        assert await users.lock_normal_by_id(ctx_initial.user_id) is not None
        assert (
            await conversations.lock_normal_for_user(
                ctx_initial.user_id,
                ctx_initial.conversation_id,
            )
            is not None
        )
        # Complete turn 1 with an assistant message
        t1_msg = await messages.create_assistant(
            ctx_initial.user_id,
            ctx_initial.conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=ctx_initial.request_message_id,
                turn_id=ctx_initial.turn_id,
                content="Turn 1 reply",
            ),
        )
        assert (
            await turns.mark_completed(
                ctx_initial.user_id,
                ctx_initial.conversation_id,
                ctx_initial.turn_id,
                final_message_id=t1_msg.id,
                first_token_at=None,
            )
            is not None
        )
        # Create an inactive turn (e.g., superseded attempt) whose assistant message must be excluded
        inactive_turn = await turns.create_running(
            ctx_initial.user_id,
            ctx_initial.conversation_id,
            CreateTurn(
                turn_no=2,
                request_message_id=ctx_initial.request_message_id,
                attempt_no=2,
                is_active=False,
                provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
                model="scripted-test-model",
            ),
        )
        inactive_msg = await messages.create_assistant(
            ctx_initial.user_id,
            ctx_initial.conversation_id,
            CreateAssistantMessage(
                sequence_no=3,
                request_message_id=ctx_initial.request_message_id,
                turn_id=inactive_turn.id,
                content="Inactive reply that should not appear",
            ),
        )
        assert (
            await turns.mark_completed(
                ctx_initial.user_id,
                ctx_initial.conversation_id,
                inactive_turn.id,
                final_message_id=inactive_msg.id,
                first_token_at=None,
            )
            is not None
        )
        # Create second user request and active turn 3
        second_request = await messages.create_user(
            ctx_initial.user_id,
            ctx_initial.conversation_id,
            CreateUserMessage(
                sequence_no=4,
                content="Follow-up question",
                client_message_id=uuid4(),
            ),
        )
        active_turn = await turns.create_running(
            ctx_initial.user_id,
            ctx_initial.conversation_id,
            CreateTurn(
                turn_no=3,
                request_message_id=second_request.id,
                provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
                model="scripted-test-model",
            ),
        )
        # Add a stray tool message on the inactive turn too
        await messages.create_tool(
            ctx_initial.user_id,
            ctx_initial.conversation_id,
            CreateToolMessage(
                sequence_no=5,
                request_message_id=ctx_initial.request_message_id,
                turn_id=inactive_turn.id,
                tool_call_id="inactive-call",
                content="ignored",
            ),
        )

    second_ctx = AgentExecutionContext(
        user_id=ctx_initial.user_id,
        conversation_id=ctx_initial.conversation_id,
        request_message_id=second_request.id,
        turn_id=active_turn.id,
    )
    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    persistence = RepositoryMessagePersistence(
        session_factory,
        adapter,
        context_message_limit=2,
    )

    loaded = await persistence.load_context(second_ctx)

    # Active messages up to seq 4 are seq 1 (user), seq 2 (assistant), seq 4 (user).
    # With context_message_limit=2, only seq 2 and seq 4 are loaded (seq 3 inactive & seq 5 > max_seq excluded).
    assert [m.sequence_no for m in loaded] == [2, 4]
    assert loaded[0].turn_id == ctx_initial.turn_id
    assert loaded[1].turn_id is None


class InMemoryGraphPersistence(BaseMessagePersistence):
    """In-memory persistence double for direct middleware and AgentRunner tests."""

    def __init__(
        self,
        *,
        on_complete_turn: Callable[[int, datetime | None], None] | None = None,
    ) -> None:
        self.messages: list[PersistedMessage] = []
        self.tool_results: list[tuple[ToolInvocation, ToolExecutionResult]] = []
        self.first_token_at_calls: list[datetime | None] = []
        self.step_usage_calls: list[TurnUsage | None] = []
        self.complete_turn_called = False
        self.complete_turn_calls: list[tuple[int, datetime | None, datetime | None]] = []
        self.fail_and_repair_calls: list[tuple[str, str, datetime | None]] = []
        self._on_complete_turn = on_complete_turn
        self._next_id = 100
        self._next_seq = 2
        self._usage: TurnUsage | None = None
        self._model_calls = 0
        self._tool_calls = 0
        self._first_token_at: datetime | None = None
        self._clock_now = datetime(2026, 7, 26, 12, 0, 0, tzinfo=UTC)

    @override
    async def load_context(
        self,
        context: AgentExecutionContext,
    ) -> Sequence[PersistedMessage]:
        return (
            PersistedMessage(
                id=context.request_message_id,
                user_id=context.user_id,
                conversation_id=context.conversation_id,
                sequence_no=1,
                role=MessageRole.USER,
                content="Run the scripted test.",
            ),
        )

    @override
    async def persist_assistant(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
        *,
        first_token_at: datetime | None = None,
        step_usage: TurnUsage | None = None,
    ) -> tuple[PersistedMessage, TurnUsage | None]:
        del completion_id
        self.first_token_at_calls.append(first_token_at)
        self.step_usage_calls.append(step_usage)
        self._model_calls += 1
        if self._first_token_at is None and first_token_at is not None:
            self._first_token_at = first_token_at
        if step_usage is not None:
            self._usage = (
                step_usage if self._usage is None else self._usage.add(step_usage)
            )
        tool_calls = _persisted_tool_calls(message) or None
        content = message.content if isinstance(message.content, str) and message.content else None
        persisted = PersistedMessage(
            id=self._next_id,
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            sequence_no=self._next_seq,
            role=MessageRole.ASSISTANT,
            content=content,
            tool_calls=tool_calls,
            request_message_id=context.request_message_id,
            turn_id=context.turn_id,
            created_at=self._clock_now,
        )
        self._next_id += 1
        self._next_seq += 1
        self.messages.append(persisted)
        return persisted, self._usage

    @override
    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        self.tool_results.append((invocation, result))
        self._tool_calls += 1
        context = invocation.context
        persisted = PersistedMessage(
            id=self._next_id,
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            sequence_no=self._next_seq,
            role=MessageRole.TOOL,
            content=result.content,
            tool_call_id=invocation.tool_call_id,
            request_message_id=context.request_message_id,
            turn_id=context.turn_id,
            created_at=self._clock_now,
        )
        self._next_id += 1
        self._next_seq += 1
        self.messages.append(persisted)
        return persisted

    @override
    async def complete_turn(
        self,
        context: AgentExecutionContext,
        *,
        final_message_id: int,
        first_token_at: datetime | None = None,
        finished_at: datetime | None = None,
    ) -> TurnTerminalSummary:
        del context
        self.complete_turn_called = True
        self.complete_turn_calls.append((final_message_id, first_token_at, finished_at))
        if self._on_complete_turn is not None:
            self._on_complete_turn(final_message_id, first_token_at)
        resolved_first_token = (
            self._first_token_at if self._first_token_at is not None else first_token_at
        )
        return TurnTerminalSummary(
            turn_status=TurnStatus.COMPLETED,
            final_message_id=final_message_id,
            model_calls=self._model_calls,
            tool_calls=self._tool_calls,
            usage=self._usage,
            first_token_at=resolved_first_token,
            finished_at=finished_at if finished_at is not None else self._clock_now,
        )

    @override
    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
        *,
        first_token_at: datetime | None = None,
    ) -> TurnTerminalSummary | None:
        del context
        self.fail_and_repair_calls.append((code, message, first_token_at))
        resolved_first_token = (
            self._first_token_at if self._first_token_at is not None else first_token_at
        )
        return TurnTerminalSummary(
            turn_status=TurnStatus.FAILED,
            final_message_id=None,
            model_calls=self._model_calls,
            tool_calls=self._tool_calls,
            usage=self._usage,
            first_token_at=resolved_first_token,
            finished_at=self._clock_now,
            error_code=code,
            error_message=message,
        )


def build_in_memory_runner(
    *,
    model: ScriptedStreamingChatModel,
    registry: ToolRegistry,
    persistence: BaseMessagePersistence,
    sink: BaseAgentEventSink,
    event_sink_factory: BaseAgentEventSinkFactory | None = None,
    completion_ids: tuple[str, ...] = ("completion-1", "completion-2", "completion-3"),
    max_model_calls: int = 4,
    max_tool_calls: int = 8,
    cancel_repair_timeout_seconds: float = 5.0,
    clock: BaseClock | None = None,
    tool_executor: BaseToolExecutor | None = None,
) -> tuple[AgentRunner, StaticEventSinkFactory | BaseAgentEventSinkFactory]:
    adapter = FakeChatModelAdapter(model)
    factory = event_sink_factory or StaticEventSinkFactory(sink)
    runner = AgentRunner(
        provider_adapter=adapter,
        provider_config=provider_config(),
        persistence=persistence,
        tool_registry=registry,
        tool_executor=tool_executor or registry.executor,
        event_sink_factory=factory,
        completion_id_factory=SequenceCompletionIdFactory(completion_ids),
        clock=clock or FixedClock(),
        agent_factory=AgentFactory(),
        system_prompt="Follow the scripted test.",
        context_message_limit=100,
        max_model_calls=max_model_calls,
        max_tool_calls=max_tool_calls,
        cancel_repair_timeout_seconds=cancel_repair_timeout_seconds,
    )
    return runner, factory


async def run_middleware_graph(
    *,
    model: ScriptedStreamingChatModel,
    registry: ToolRegistry,
    persistence: BaseMessagePersistence,
    max_model_calls: int = 4,
    max_tool_calls: int = 8,
    first_token_at_getter: Callable[[], datetime | None] | None = None,
) -> tuple[MessagePersistenceMiddleware, list[InternalAgentEvent]]:
    context = AgentExecutionContext(
        user_id=1,
        conversation_id=10,
        request_message_id=20,
        turn_id=30,
    )
    completion_tracker = ModelCompletionTracker()
    tool_execution = ToolExecutionMiddleware(
        context=context,
        executor=registry.executor,
        persistence=persistence,
        coordinator=ParallelToolCoordinator(),
    )
    limits = LimitMiddleware(
        max_model_calls=max_model_calls,
        max_tool_calls=max_tool_calls,
    )
    persistence_mw = MessagePersistenceMiddleware(
        persistence,
        context,
        completion_tracker,
        tool_execution,
        first_token_at_getter=first_token_at_getter,
    )
    # create_agent runs aafter_model in reverse order: limits -> persistence
    graph = AgentFactory().build(
        model=model,
        tools=registry.snapshot(context),
        system_prompt="Follow the scripted test.",
        middleware=(persistence_mw, limits, tool_execution),
    )
    internal_events: list[InternalAgentEvent] = []
    completion_index = 0
    async for raw_item in graph.astream(
        InputAgentState(messages=[HumanMessage(content="Run tool")]),
        stream_mode=("messages", "updates", "custom"),
        version="v2",
    ):
        mode = raw_item["type"]
        payload = raw_item["data"]
        if mode == "messages":
            assert isinstance(payload, tuple) and len(payload) == 2
            chunk, metadata = payload
            if (
                isinstance(chunk, AIMessageChunk)
                and isinstance(metadata, dict)
                and metadata.get("langgraph_node") == "model"
            ):
                if completion_tracker.active_completion_id is None:
                    completion_index += 1
                    completion_tracker.start(f"completion-{completion_index}")
                if chunk.id is not None:
                    completion_tracker.observe(chunk.id)
                if chunk.chunk_position == "last":
                    assert chunk.id is not None
                    completion_tracker.finish(chunk.id)
        elif mode == "custom":
            internal_events.append(InternalAgentEvent.model_validate(payload))
    return persistence_mw, internal_events


class TestMiddlewareInvalidToolCalls:
    """In-memory create_agent middleware tests for F3 Option A self-healing."""

    @pytest_asyncio.fixture(autouse=True)
    async def clean_business_tables(self) -> AsyncIterator[None]:
        yield

    async def test_invalid_tool_call_with_id_and_name_heals_via_invalid_arguments_tool_message(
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
                    message_id="step-1-mixed",
                    calls=(
                        ScriptedToolCall(
                            id="good_1",
                            name="echo",
                            argument_fragments=('{"value":"ok"}',),
                        ),
                    ),
                    invalid_calls=(
                        ScriptedInvalidToolCall(
                            id="bad_1",
                            name="echo",
                            argument_fragments=("{bad}",),
                        ),
                    ),
                    usage=ScriptedUsage(input_tokens=10, output_tokens=4),
                ),
                ScriptedTextResponse(
                    message_id="step-2-fixed",
                    chunks=("Fixed",),
                    usage=ScriptedUsage(input_tokens=15, output_tokens=5),
                ),
            )
        )
        persistence = InMemoryGraphPersistence()
        first_token_at = datetime(2026, 7, 26, 12, 0, 1, tzinfo=UTC)

        persistence_mw, internal_events = await run_middleware_graph(
            model=model,
            registry=registry,
            persistence=persistence,
            first_token_at_getter=lambda: first_token_at,
        )

        assert not persistence.complete_turn_called
        assert persistence_mw.final_message_id == persistence.messages[-1].id
        assert persistence_mw.cumulative_usage == TurnUsage(
            input_tokens=25,
            output_tokens=9,
            total_tokens=34,
        )
        assert persistence.first_token_at_calls == [first_token_at, first_token_at]
        assert trace.entries == ["echo:ok"]
        assert model.call_count == 2

        # Step 1 assistant persisted both calls in order with raw args preserved for bad_1
        assert [m.role for m in persistence.messages] == [
            MessageRole.ASSISTANT,
            MessageRole.TOOL,
            MessageRole.TOOL,
            MessageRole.ASSISTANT,
        ]
        step_1_calls = persistence.messages[0].tool_calls
        assert step_1_calls is not None
        assert [(c.id, c.function.name, c.function.arguments) for c in step_1_calls] == [
            ("good_1", "echo", '{"value":"ok"}'),
            ("bad_1", "echo", "{bad}"),
        ]

        # Tool messages persisted in index order: good_1 success, bad_1 tool_invalid_arguments
        assert [m.tool_call_id for m in persistence.messages[1:3]] == ["good_1", "bad_1"]
        assert persistence.tool_results[0][1].success is True
        assert persistence.tool_results[1][1].success is False
        assert persistence.tool_results[1][1].error_code == "tool_invalid_arguments"
        assert persistence.messages[3].content == "Fixed"

        # Internal events emitted for bad_1 include tool.started, message.persisted, and tool.failed
        failed_events = [
            event.root
            for event in internal_events
            if isinstance(event.root, InternalToolFailed)
        ]
        completed_events = [
            event.root
            for event in internal_events
            if isinstance(event.root, InternalToolCompleted)
        ]
        started_events = [
            event.root
            for event in internal_events
            if isinstance(event.root, InternalToolStarted)
        ]
        persisted_events = [
            event.root
            for event in internal_events
            if isinstance(event.root, InternalMessagePersisted)
        ]
        assert {e.invocation.tool_call_id for e in started_events} == {"good_1", "bad_1"}
        assert [e.invocation.tool_call_id for e in completed_events] == ["good_1"]
        assert len(failed_events) == 1
        assert failed_events[0].invocation.tool_call_id == "bad_1"
        assert failed_events[0].result.error_code == "tool_invalid_arguments"
        assert persisted_events[-1].usage == TurnUsage(
            input_tokens=25,
            output_tokens=9,
            total_tokens=34,
        )

        # Step 2 model observed both ToolMessages
        step_2_tool_messages = [
            m for m in model.observed_messages[1] if isinstance(m, ToolMessage)
        ]
        assert [(m.tool_call_id, m.status) for m in step_2_tool_messages] == [
            ("good_1", "success"),
            ("bad_1", "error"),
        ]
        assert "tool_invalid_arguments" in str(step_2_tool_messages[1].content)

    async def test_pure_invalid_tool_call_with_id_and_name_heals_via_invalid_arguments_tool_message(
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
                    message_id="step-1-only-invalid",
                    content="Let me run echo...",
                    calls=(),
                    invalid_calls=(
                        ScriptedInvalidToolCall(
                            id="bad_only",
                            name="echo",
                            argument_fragments=("not-json",),
                        ),
                    ),
                ),
                ScriptedTextResponse(
                    message_id="step-2-recovered",
                    chunks=("Recovered",),
                ),
            )
        )
        persistence = InMemoryGraphPersistence()

        persistence_mw, internal_events = await run_middleware_graph(
            model=model,
            registry=registry,
            persistence=persistence,
        )

        assert not persistence.complete_turn_called
        assert model.call_count == 2
        assert trace.entries == []
        assert [m.role for m in persistence.messages] == [
            MessageRole.ASSISTANT,
            MessageRole.TOOL,
            MessageRole.ASSISTANT,
        ]
        assert persistence.messages[0].content == "Let me run echo..."
        assert persistence.messages[0].tool_calls is not None
        assert [
            (c.id, c.function.name, c.function.arguments)
            for c in persistence.messages[0].tool_calls
        ] == [("bad_only", "echo", "not-json")]
        assert persistence.messages[1].tool_call_id == "bad_only"
        assert persistence.messages[1].content is not None
        assert "tool_invalid_arguments" in persistence.messages[1].content
        assert persistence.messages[2].content == "Recovered"
        assert persistence_mw.final_message_id == persistence.messages[2].id
        failed_events = [
            event.root
            for event in internal_events
            if isinstance(event.root, InternalToolFailed)
        ]
        assert len(failed_events) == 1
        assert failed_events[0].invocation.tool_call_id == "bad_only"
        assert failed_events[0].result.error_code == "tool_invalid_arguments"

    async def test_mixed_slow_valid_and_invalid_tool_call_commits_in_index_order(
        self,
    ) -> None:
        trace = ToolTrace()
        slow_started = asyncio.Event()
        release_slow = asyncio.Event()
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )
        registry.register(
            barrier_tool(
                trace,
                name="slow",
                started=slow_started,
                release=release_slow,
            )
        )
        model = ScriptedStreamingChatModel(
            script=(
                ScriptedToolResponse(
                    message_id="step-1-slow-and-invalid",
                    calls=(
                        ScriptedToolCall(
                            id="slow_0",
                            name="slow",
                            argument_fragments=('{"value":"first"}',),
                        ),
                    ),
                    invalid_calls=(
                        ScriptedInvalidToolCall(
                            id="bad_1",
                            name="slow",
                            argument_fragments=("{bad}",),
                        ),
                    ),
                ),
                ScriptedTextResponse(
                    message_id="step-2-ordered",
                    chunks=("Ordered",),
                ),
            )
        )
        persistence = InMemoryGraphPersistence()

        async with asyncio.TaskGroup() as tasks:
            graph_task = tasks.create_task(
                run_middleware_graph(
                    model=model,
                    registry=registry,
                    persistence=persistence,
                )
            )
            await slow_started.wait()
            # Even though bad_1 fails instantaneously, it must wait for index 0 (slow_0) to commit
            assert persistence.tool_results == []
            release_slow.set()
        persistence_mw, _ = graph_task.result()

        assert persistence_mw.final_message_id == persistence.messages[-1].id
        assert [inv.tool_call_id for inv, _ in persistence.tool_results] == [
            "slow_0",
            "bad_1",
        ]
        assert persistence.tool_results[0][1].success is True
        assert persistence.tool_results[1][1].success is False
        assert persistence.tool_results[1][1].error_code == "tool_invalid_arguments"


class TestAgentRunnerUnit:
    """In-memory AgentRunner tests for F2 sequence, F6 tail chunk, usage & F3 Option A."""

    @pytest_asyncio.fixture(autouse=True)
    async def clean_business_tables(self) -> AsyncIterator[None]:
        yield

    async def test_runner_writes_completed_and_done_before_releasing_and_completing_turn(
        self,
    ) -> None:
        events: list[str] = []

        def record_sink_event(event: OutboundStreamEvent) -> None:
            if isinstance(event.root, OutboundAgentEvent):
                events.append(event.root.data.type.value)
            elif isinstance(event.root, OutboundDone):
                events.append(event.root.data)

        sink = RecordingEventSink(on_append=record_sink_event)
        persistence = InMemoryGraphPersistence(
            on_complete_turn=lambda _final_id, _ft: events.append("complete_turn")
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
                    message_id="step-1-tool",
                    calls=(
                        ScriptedToolCall(
                            id="call-1",
                            name="echo",
                            argument_fragments=('{"value":"hi"}',),
                        ),
                    ),
                    usage=ScriptedUsage(input_tokens=10, output_tokens=5),
                ),
                ScriptedTextResponse(
                    message_id="step-2-final",
                    chunks=("Done",),
                    usage=ScriptedUsage(input_tokens=20, output_tokens=7),
                ),
            )
        )
        t_clock = datetime(2026, 7, 26, 12, 30, 0, tzinfo=UTC)
        runner, factory = build_in_memory_runner(
            model=model,
            registry=registry,
            persistence=persistence,
            sink=sink,
            clock=FixedClock(t_clock),
        )
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=10,
            request_message_id=20,
            turn_id=30,
        )

        await runner.run(
            context,
            on_before_complete=lambda: events.append("release_slot"),
        )

        assert isinstance(factory, StaticEventSinkFactory)
        assert factory.contexts == [context]
        assert events[-4:] == [
            "agent.loop.completed",
            "[DONE]",
            "release_slot",
            "complete_turn",
        ]
        assert persistence.complete_turn_calls == [
            (persistence.messages[-1].id, t_clock, t_clock)
        ]

        agent_envelopes = [
            event.root.data
            for event in sink.events
            if isinstance(event.root, OutboundAgentEvent)
        ]
        assert all(env.turn_id == "30" for env in agent_envelopes)
        assert all("request_message_id" not in env.model_dump() for env in agent_envelopes)

        persisted_events = [
            env.data
            for env in agent_envelopes
            if isinstance(env.data, MessagePersistedData)
        ]
        assert len(persisted_events) == 3
        assert all(item.message.turn_id == "30" for item in persisted_events)
        assert all(item.message.created_at == persistence._clock_now for item in persisted_events)
        assert persisted_events[0].message_kind == "assistant"
        assert persisted_events[0].usage == TurnUsageResponse(
            input_tokens=10,
            output_tokens=5,
            total_tokens=15,
        )
        assert persisted_events[1].message_kind == "tool"
        assert persisted_events[1].usage is None
        assert persisted_events[2].message_kind == "assistant"
        assert persisted_events[2].usage == TurnUsageResponse(
            input_tokens=30,
            output_tokens=12,
            total_tokens=42,
        )

        completed_events = [
            env.data
            for env in agent_envelopes
            if isinstance(env.data, LoopCompletedData)
        ]
        assert len(completed_events) == 1
        assert completed_events[0].final_message_id == str(persistence.messages[-1].id)
        assert completed_events[0].model_calls == 2
        assert completed_events[0].tool_calls == 1
        assert completed_events[0].first_token_at == t_clock
        assert completed_events[0].finished_at == t_clock
        assert completed_events[0].usage == TurnUsageResponse(
            input_tokens=30,
            output_tokens=12,
            total_tokens=42,
        )

    async def test_runner_emits_delta_on_chunk_position_last_and_ignores_usage_only_chunk(
        self,
    ) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=11,
            request_message_id=21,
            turn_id=31,
        )
        registry = ToolRegistry(
            default_timeout_seconds=5,
            default_max_output_bytes=10_000,
        )

        # Case 1: chunk_position="last" carries content="tail" and finish_reason="stop"
        sink_tail = RecordingEventSink()
        persistence_tail = InMemoryGraphPersistence()
        model_tail = ScriptedStreamingChatModel(
            script=(
                ScriptedTextResponse(
                    message_id="tail-msg",
                    chunks=("tail",),
                    finish_reason="stop",
                    usage=ScriptedUsage(input_tokens=8, output_tokens=3),
                    mark_last_chunk=True,
                ),
            )
        )
        t_clock = datetime(2026, 7, 26, 12, 31, 0, tzinfo=UTC)
        runner_tail, _ = build_in_memory_runner(
            model=model_tail,
            registry=registry,
            persistence=persistence_tail,
            sink=sink_tail,
            clock=FixedClock(t_clock),
        )

        await runner_tail.run(context)

        tail_chunks = [
            event.root.data
            for event in sink_tail.events
            if isinstance(event.root, OutboundChatCompletion)
        ]
        assert len(tail_chunks) == 1
        assert tail_chunks[0].choices[0].delta.content == "tail"
        assert tail_chunks[0].choices[0].finish_reason is FinishReason.STOP
        assert persistence_tail.complete_turn_calls == [
            (persistence_tail.messages[-1].id, t_clock, t_clock)
        ]
        assert sink_tail.events[-1].root.kind == "done"

        # Case 2: trailing usage-only chunk (empty content & tool_call_chunks) is safely ignored
        sink_usage = RecordingEventSink()
        persistence_usage = InMemoryGraphPersistence()
        model_usage = ScriptedStreamingChatModel(
            script=(
                ScriptedTextResponse(
                    message_id="usage-msg",
                    chunks=("Hello ", "world"),
                    finish_reason="stop",
                    usage=ScriptedUsage(input_tokens=12, output_tokens=7),
                    emit_usage_only_chunk=True,
                ),
            )
        )
        runner_usage, _ = build_in_memory_runner(
            model=model_usage,
            registry=registry,
            persistence=persistence_usage,
            sink=sink_usage,
            clock=FixedClock(t_clock),
        )

        await runner_usage.run(context)

        usage_chunks = [
            event.root.data
            for event in sink_usage.events
            if isinstance(event.root, OutboundChatCompletion)
        ]
        assert [c.choices[0].delta.content for c in usage_chunks] == [
            "Hello ",
            "world",
        ]
        assert usage_chunks[-1].choices[0].finish_reason is FinishReason.STOP
        completed = [
            event.root.data.data
            for event in sink_usage.events
            if isinstance(event.root, OutboundAgentEvent)
            and isinstance(event.root.data.data, LoopCompletedData)
        ]
        assert len(completed) == 1
        assert completed[0].usage == TurnUsageResponse(
            input_tokens=12,
            output_tokens=7,
            total_tokens=19,
        )
        assert persistence_usage.complete_turn_called is True

    async def test_runner_heals_invalid_tool_call_and_continues_to_completion(
        self,
    ) -> None:
        context = AgentExecutionContext(
            user_id=1,
            conversation_id=12,
            request_message_id=22,
            turn_id=32,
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
                    message_id="runner-mixed-invalid",
                    calls=(
                        ScriptedToolCall(
                            id="good_1",
                            name="echo",
                            argument_fragments=('{"value":"ok"}',),
                        ),
                    ),
                    invalid_calls=(
                        ScriptedInvalidToolCall(
                            id="bad_1",
                            name="echo",
                            argument_fragments=("{bad}",),
                        ),
                    ),
                    usage=ScriptedUsage(input_tokens=10, output_tokens=4),
                ),
                ScriptedTextResponse(
                    message_id="runner-recovered",
                    chunks=("Fixed via runner",),
                    usage=ScriptedUsage(input_tokens=15, output_tokens=6),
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
        )

        await runner.run(context)

        assert persistence.complete_turn_called is True
        assert trace.entries == ["echo:ok"]
        assert sink.events[-1].root.kind == "done"

        tool_failed = [
            event.root.data.data
            for event in sink.events
            if isinstance(event.root, OutboundAgentEvent)
            and isinstance(event.root.data.data, ToolFailedData)
        ]
        assert len(tool_failed) == 1
        assert tool_failed[0].tool_call_id == "bad_1"
        assert tool_failed[0].code == "tool_invalid_arguments"

        # Turn 2 context build with production OpenAI adapter succeeds with raw "{bad}" persisted
        turn1_history = (
            *(await persistence.load_context(context)),
            *persistence.messages,
        )
        restored = build_context(
            turn1_history,
            adapter=OpenAIChatCompletionsAdapter(CompatibilityProfile.OPENAI),
            message_limit=50,
        )
        assert isinstance(restored[1], AIMessage)
        assert len(restored[1].tool_calls) == 1
        assert len(restored[1].invalid_tool_calls) == 1
        assert restored[1].invalid_tool_calls[0]["args"] == "{bad}"
