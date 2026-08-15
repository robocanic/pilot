"""Real-PostgreSQL integration coverage for the Phase 1 Agent Runner."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import override
from uuid import uuid4

import pytest
from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseMessagePersistence,
    BaseToolExecutor,
    CompatibilityProfile,
    OutboundAgentEvent,
    OutboundStreamEvent,
    PersistedMessage,
    ProviderConfig,
    ProviderName,
    ToolExecutionResult,
    ToolInvocation,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.middleware import RepositoryMessagePersistence
from backend.app.agent.runner import AgentRunner, BaseClock
from backend.app.agent.tools import ToolRegistry
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateConversation,
    CreateUserMessage,
    MessageRepository,
    UserRepository,
    session_scope,
)
from backend.app.schemas import AgentEventType
from backend.tests.agent.fixtures.contract_trace import SequenceCompletionIdFactory
from backend.tests.fakes.llm import (
    FakeChatModelAdapter,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
)
from backend.tests.fakes.tools import ToolTrace, barrier_tool, successful_tool
from backend.tests.integration.db.conftest import (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)
from backend.tests.support.users import ensure_test_user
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

    def __init__(self, *, fail_on_call: int | None = None) -> None:
        self.events: list[OutboundStreamEvent] = []
        self.calls = 0
        self.fail_on_call = fail_on_call

    async def append(self, event: OutboundStreamEvent) -> str:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise ConnectionError("private scripted EventSink failure")
        self.events.append(event)
        return f"{self.calls}-0"


class FixedClock(BaseClock):
    def now(self) -> datetime:
        return datetime(2026, 7, 26, 12, 0, tzinfo=UTC)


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
        assert await conversations.mark_running(user_id, conversation.id) is not None
    return AgentExecutionContext(
        user_id=user_id,
        conversation_id=conversation.id,
        request_message_id=request.id,
    )


def build_runner(
    session_factory: AsyncSessionFactory,
    *,
    model: ScriptedStreamingChatModel,
    registry: ToolRegistry,
    sink: BaseAgentEventSink,
    completion_ids: tuple[str, ...] = ("completion-1", "completion-2"),
    max_model_calls: int = 4,
    max_tool_calls: int = 8,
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
        event_sink=sink,
        completion_id_factory=SequenceCompletionIdFactory(completion_ids),
        clock=FixedClock(),
        agent_factory=AgentFactory(),
        system_prompt="Follow the scripted test.",
        context_message_limit=100,
        max_model_calls=max_model_calls,
        max_tool_calls=max_tool_calls,
    )
    return runner, selected_adapter


async def load_loop_state(
    session_factory: AsyncSessionFactory,
    context: AgentExecutionContext,
) -> tuple[str, tuple[object, ...]]:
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
