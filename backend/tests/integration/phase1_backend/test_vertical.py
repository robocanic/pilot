"""Real PostgreSQL/Redis vertical integration for the Phase 1 backend."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import cast, override
from uuid import uuid4

import pytest
from backend.app.agent import (
    AgentExecutionContext,
    AgentStatus,
    CompatibilityProfile,
    OutboundAgentEvent,
    OutboundDone,
    OutboundStreamEvent,
    PersistedToolCall,
    ProviderName,
    ProviderState,
    ToolCallFunction,
    TurnStatus,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.runner import BaseClock
from backend.app.agent.tools import ToolDefinition, ToolOutput, ToolRegistry
from backend.app.api.dependencies import RedisAgentEventSinkFactory
from backend.app.common.config import RedisSettings, Settings
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateTurn,
    CreateUserMessage,
    MessageRepository,
    TurnRepository,
    create_session_factory,
    session_scope,
)
from backend.app.main import AgentRuntimeComponents, create_app
from backend.app.schemas import (
    AgentEventEnvelope,
    AgentEventType,
    LoopStartedData,
    TurnUsageResponse,
)
from backend.app.schemas.turn import TurnListResponse
from backend.app.services import (
    ConversationEventStore,
    RedisStreamEntry,
    RedisStreamId,
    TaskRegistry,
)
from backend.tests.agent.fixtures.contract_trace import SequenceCompletionIdFactory
from backend.tests.fakes.llm import (
    FakeChatModelAdapter,
    ScriptedFailure,
    ScriptedStep,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
)
from backend.tests.fakes.tools import (
    FakeToolArguments,
    ToolTrace,
    barrier_tool,
    successful_tool,
)
from backend.tests.support.users import TEST_USER_PASSWORD, ensure_test_user
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import BaseModel, PrivateAttr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.types import Message, Scope

pytestmark = [pytest.mark.plan11, pytest.mark.asyncio]


class FixedClock(BaseClock):
    @override
    def now(self) -> datetime:
        return datetime(2026, 7, 26, 12, 0, tzinfo=UTC)


class BarrierStreamingChatModel(ScriptedStreamingChatModel):
    """Pause after the first final-text chunk without relying on timing."""

    _final_chunk_started: asyncio.Event = PrivateAttr()
    _release_final_chunk: asyncio.Event = PrivateAttr()
    _paused: bool = PrivateAttr(default=False)

    def __init__(
        self,
        *,
        script: tuple[ScriptedStep, ...],
        final_chunk_started: asyncio.Event,
        release_final_chunk: asyncio.Event,
    ) -> None:
        super().__init__(script=script)
        self._final_chunk_started = final_chunk_started
        self._release_final_chunk = release_final_chunk

    @override
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        async for chunk in super()._astream(
            messages,
            stop=stop,
            run_manager=run_manager,
            **kwargs,
        ):
            yield chunk
            if self.call_count == 2 and not self._paused:
                self._paused = True
                self._final_chunk_started.set()
                await self._release_final_chunk.wait()


async def _ensure_user(
    engine: AsyncEngine,
    *,
    user_id: int,
    display_name: str,
) -> None:
    factory = create_session_factory(engine)
    async with session_scope(factory) as session:
        await ensure_test_user(
            session,
            user_id=user_id,
            display_name=display_name,
        )


def _runtime(
    model: ScriptedStreamingChatModel,
    registry: ToolRegistry,
    *,
    completion_ids: tuple[str, ...],
) -> AgentRuntimeComponents:
    return AgentRuntimeComponents(
        provider_adapter=FakeChatModelAdapter(model),
        tool_registry=registry,
        tool_executor=registry.executor,
        completion_id_factory=SequenceCompletionIdFactory(completion_ids),
        clock=FixedClock(),
        agent_factory=AgentFactory(),
    )


async def _authenticate_client(client: AsyncClient) -> None:
    client.headers["Origin"] = str(client.base_url).rstrip("/")
    bootstrap = await client.get("/api/v1/bootstrap")
    if bootstrap.status_code == 401:
        bootstrap = await client.post(
            "/api/v1/auth/login",
            json={
                "email": "test-user-1@example.com",
                "password": TEST_USER_PASSWORD,
            },
        )
    assert bootstrap.status_code == 200
    client.headers.update(
        {
            "Origin": str(client.base_url).rstrip("/"),
            "X-CSRF-Token": str(bootstrap.json()["csrf_token"]),
        }
    )


async def _read_until(
    store: ConversationEventStore,
    *,
    predicate: Callable[[RedisStreamEntry], bool],
    cursor: RedisStreamId | None = None,
) -> tuple[tuple[RedisStreamEntry, ...], RedisStreamId]:
    current = cursor or RedisStreamId.parse("0-0")
    entries: list[RedisStreamEntry] = []
    async with asyncio.timeout(10):
        while True:
            batch = await store.read_after(current, block_milliseconds=500)
            for entry in batch:
                entries.append(entry)
                current = entry.id
                if predicate(entry):
                    return tuple(entries), current


async def _disconnect_sse_after(
    app: FastAPI,
    *,
    path: str,
    event_name: str,
    headers: tuple[tuple[bytes, bytes], ...] = (),
) -> RedisStreamId:
    disconnect = asyncio.Event()
    request_sent = False
    response_status: int | None = None
    cursor: RedisStreamId | None = None

    async def receive() -> Message:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        nonlocal response_status, cursor
        if message["type"] == "http.response.start":
            response_status = message["status"]
            return
        if message["type"] != "http.response.body":
            return
        body = message.get("body", b"").decode("utf-8")
        if f"event: {event_name}\n" not in body:
            return
        for line in body.splitlines():
            if line.startswith("id: "):
                cursor = RedisStreamId.parse(line.removeprefix("id: "))
                disconnect.set()
                return

    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"after=0-0",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    async with asyncio.timeout(10):
        await app(scope, receive, send)
    assert response_status == 200
    if cursor is None:
        raise AssertionError("SSE disconnect driver did not observe the target event")
    return cursor


def _counting_barrier_tool(
    trace: ToolTrace,
    *,
    started: asyncio.Event,
    release: asyncio.Event,
    expected_count: int,
) -> ToolDefinition:
    entered = 0

    async def execute(
        arguments: BaseModel,
        context: AgentExecutionContext,
    ) -> ToolOutput:
        nonlocal entered
        parsed = FakeToolArguments.model_validate(arguments)
        trace.entries.append(f"echo:start:{parsed.value}")
        trace.contexts.append(context)
        entered += 1
        if entered == expected_count:
            started.set()
        await release.wait()
        return ToolOutput(root={"echo": parsed.value})

    return ToolDefinition(
        name="echo",
        description="Wait until the test releases all active Agent Loops.",
        args_schema=FakeToolArguments,
        handler=execute,
    )


async def test_http_agent_redis_sse_happy_path_resume_and_isolation(
    plan11_settings: Settings,
    plan11_engine: AsyncEngine,
    plan11_redis: Redis,
) -> None:
    settings = plan11_settings
    await _ensure_user(plan11_engine, user_id=1, display_name="Plan 11 User")
    await _ensure_user(plan11_engine, user_id=2, display_name="Other User")
    tool_started = asyncio.Event()
    release_tool = asyncio.Event()
    final_chunk_started = asyncio.Event()
    release_final_chunk = asyncio.Event()
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(
        barrier_tool(
            trace,
            name="echo",
            started=tool_started,
            release=release_tool,
        )
    )
    model = BarrierStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="tool-response",
                calls=(
                    ScriptedToolCall(
                        id="call-echo",
                        name="echo",
                        argument_fragments=('{"value":', '"hello"}'),
                    ),
                ),
                provider_state=ProviderState({"private_continuation": "secret"}),
            ),
            ScriptedTextResponse(
                message_id="final-response",
                chunks=("Final ", "answer."),
            ),
        ),
        final_chunk_started=final_chunk_started,
        release_final_chunk=release_final_chunk,
    )
    app = create_app(
        settings,
        agent_runtime=_runtime(
            model,
            registry,
            completion_ids=("completion-tool", "completion-final"),
        ),
    )

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=str(settings.application.base_url),
        ) as client:
            await _authenticate_client(client)
            client_message_id = str(uuid4())
            body = {
                "content": "Use the tool",
                "client_message_id": client_message_id,
            }
            accepted = await client.post("/api/v1/conversations", json=body)
            assert accepted.status_code == 202
            conversation_id = int(accepted.json()["conversation"]["id"])
            request_message_id = accepted.json()["turn"]["request_message_id"]
            turn_id = int(accepted.json()["turn"]["id"])
            events_path = accepted.json()["turn"]["events_url"]
            assert events_path == f"/api/v1/conversations/{conversation_id}/turns/{turn_id}/events"
            await tool_started.wait()

            idempotent = await client.post("/api/v1/conversations", json=body)
            busy = await client.post(
                "/api/v1/conversations",
                json={
                    "conversation_id": str(conversation_id),
                    "content": "Do not run twice",
                    "client_message_id": str(uuid4()),
                },
            )
            assert idempotent.status_code == 202
            assert idempotent.json()["conversation"]["id"] == str(conversation_id)
            assert idempotent.json()["turn"]["request_message_id"] == request_message_id
            assert idempotent.json()["turn"]["id"] == str(turn_id)
            assert busy.status_code == 409
            assert trace.entries == ["echo:start"]

            session_cookie = client.cookies.get(settings.auth.cookie.name)
            assert session_cookie is not None
            disconnected_cursor = await _disconnect_sse_after(
                app,
                path=events_path,
                event_name=AgentEventType.TOOL_STARTED.value,
                headers=(
                    (
                        b"cookie",
                        f"{settings.auth.cookie.name}={session_cookie}".encode("ascii"),
                    ),
                ),
            )
            task_registry = cast(TaskRegistry, app.state.agent_loop_launcher)
            assert task_registry.active_count == 1
            assert trace.entries == ["echo:start"]

            store = ConversationEventStore(
                plan11_redis,
                conversation_id=conversation_id,
                turn_id=turn_id,
                event_ttl_seconds=settings.events.redis_stream.ttl_seconds,
            )
            release_tool.set()
            await final_chunk_started.wait()
            final_prefix, prefix_cursor = await _read_until(
                store,
                cursor=disconnected_cursor,
                predicate=lambda entry: entry.event == "" and "Final " in entry.data,
            )
            assert any(entry.event == AgentEventType.TOOL_COMPLETED.value for entry in final_prefix)
            release_final_chunk.set()
            completed, _ = await _read_until(
                store,
                cursor=prefix_cursor,
                predicate=lambda entry: entry.data == "[DONE]",
            )
            assert completed[-1].data == "[DONE]"

            resumed = await client.get(
                events_path,
                params={"after": str(disconnected_cursor)},
            )
            assert resumed.status_code == 200
            assert "Final " in resumed.text
            assert resumed.text.count("data: [DONE]") == 1
            assert "private_continuation" not in resumed.text

            messages = await client.get(
                f"/api/v1/conversations/{conversation_id}/messages",
                params={"turn_id": str(turn_id)},
            )
            assert messages.status_code == 200
            assert [item["role"] for item in messages.json()["items"]] == [
                "assistant",
                "tool",
                "assistant",
            ]
            assert "provider_state" not in messages.text
            single_turn = await client.get(
                f"/api/v1/conversations/{conversation_id}/turns/{turn_id}"
            )
            assert single_turn.status_code == 200
            assert single_turn.json()["user_message"]["content"] == "Use the tool"
            assert single_turn.json()["final_message"]["content"] == "Final answer."
            assert trace.entries == ["echo:start", "echo:end"]
            assert model.call_count == 2

            session_factory = cast_session_factory(app)
            async with session_factory() as session:
                records = await MessageRepository(session).list_normal_for_conversation(
                    1,
                    conversation_id,
                    sequence_cursor=None,
                    limit=10,
                )
            assert records[1].provider_state is not None

            async with session_scope(session_factory) as session:
                other = await ConversationRepository(session).create_for_user(
                    2,
                    CreateConversation(title="Private"),
                )
            await plan11_redis.set(
                f"conversation:{other.id}:turn:1:events",
                "this key must not be read",
            )
            forbidden = await client.get(
                f"/api/v1/conversations/{other.id}/turns/1/events",
                params={"after": "0-0"},
            )
            assert forbidden.status_code == 404
            assert forbidden.json()["error"]["code"] == "turn_not_found"

            await plan11_redis.delete(
                f"conversation:{conversation_id}:turn:{turn_id}:events"
            )
            reset = await client.get(
                events_path,
                params={"after": "0-0"},
            )
            assert reset.status_code == 200
            assert "agent.stream.reset" in reset.text
            assert "terminal_stream_missing" in reset.text

            wrong_method = await client.post(events_path)
            assert wrong_method.status_code == 405
            assert wrong_method.json()["error"]["code"] == "method_not_allowed"

            deleted = await client.delete(f"/api/v1/conversations/{conversation_id}")
            assert deleted.status_code == 204
            missing_deleted = await client.get(events_path)
            assert missing_deleted.status_code == 404
            assert missing_deleted.json()["error"]["code"] == "turn_not_found"


async def test_real_task_registry_enforces_user_quota_and_validation(
    plan11_settings: Settings,
    plan11_engine: AsyncEngine,
) -> None:
    await _ensure_user(plan11_engine, user_id=1, display_name="Quota User")
    limited_loop = plan11_settings.agent.loop.model_copy(
        update={"max_active_loops_per_user": 2}
    )
    limited_agent = plan11_settings.agent.model_copy(update={"loop": limited_loop})
    settings = plan11_settings.model_copy(update={"agent": limited_agent})
    both_started = asyncio.Event()
    release = asyncio.Event()
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=60,
        default_max_output_bytes=10_000,
    )
    registry.register(
        _counting_barrier_tool(
            trace,
            started=both_started,
            release=release,
            expected_count=2,
        )
    )
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="quota-model-one",
                calls=(
                    ScriptedToolCall(
                        id="quota-call-one",
                        name="echo",
                        argument_fragments=('{"value":"one"}',),
                    ),
                ),
            ),
            ScriptedToolResponse(
                message_id="quota-model-two",
                calls=(
                    ScriptedToolCall(
                        id="quota-call-two",
                        name="echo",
                        argument_fragments=('{"value":"two"}',),
                    ),
                ),
            ),
        )
    )
    app = create_app(
        settings,
        agent_runtime=_runtime(
            model,
            registry,
            completion_ids=("quota-one", "quota-two"),
        ),
    )

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=str(settings.application.base_url),
        ) as client:
            await _authenticate_client(client)
            for index in range(2):
                accepted = await client.post(
                    "/api/v1/conversations",
                    json={
                        "content": f"active-{index}",
                        "client_message_id": str(uuid4()),
                    },
                )
                assert accepted.status_code == 202
            await both_started.wait()

            quota = await client.post(
                "/api/v1/conversations",
                json={
                    "content": "over quota",
                    "client_message_id": str(uuid4()),
                },
            )
            invalid = await client.post(
                "/api/v1/conversations",
                json={
                    "content": " ",
                    "client_message_id": str(uuid4()),
                },
            )
            assert quota.status_code == 429
            assert quota.json()["error"]["code"] == "agent_loop_quota_exceeded"
            assert invalid.status_code == 422
            assert len(trace.entries) == 2


async def test_redis_failure_blocks_auth_without_corrupting_postgres(
    plan11_settings: Settings,
    plan11_engine: AsyncEngine,
    plan11_redis: Redis,
) -> None:
    await _ensure_user(plan11_engine, user_id=1, display_name="Degraded User")
    settings = plan11_settings.model_copy(
        update={"redis": RedisSettings(url="redis://127.0.0.1:6399/13")}
    )
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedTextResponse(
                message_id="degraded-final",
                chunks=("Stored despite Redis failure.",),
            ),
        )
    )
    app = create_app(
        settings,
        agent_runtime=_runtime(
            model,
            registry,
            completion_ids=("degraded-completion",),
        ),
    )

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=str(settings.application.base_url),
        ) as client:
            client.headers["Origin"] = str(client.base_url).rstrip("/")
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "test-user-1@example.com",
                    "password": TEST_USER_PASSWORD,
                },
            )
            assert login.status_code == 503
            assert login.json()["error"]["code"] == "auth_service_unavailable"

            session_factory = cast_session_factory(app)
            async with session_factory() as session:
                conversations = await ConversationRepository(session).list_normal_for_user(
                    1,
                    cursor=None,
                    limit=10,
                )
            assert conversations == ()
            assert model.call_count == 0


async def test_fatal_model_failure_preserves_completed_history(
    plan11_settings: Settings,
    plan11_engine: AsyncEngine,
    plan11_redis: Redis,
) -> None:
    settings = plan11_settings
    await _ensure_user(plan11_engine, user_id=1, display_name="Fatal User")
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="fatal-tool-response",
                calls=(
                    ScriptedToolCall(
                        id="call-before-failure",
                        name="echo",
                        argument_fragments=('{"value":"kept"}',),
                    ),
                ),
            ),
            ScriptedFailure(message="private model failure"),
        )
    )
    app = create_app(
        settings,
        agent_runtime=_runtime(
            model,
            registry,
            completion_ids=("fatal-tool-completion", "fatal-final-completion"),
        ),
    )

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=str(settings.application.base_url),
        ) as client:
            await _authenticate_client(client)
            response = await client.post(
                "/api/v1/conversations",
                json={
                    "content": "Fail after the tool",
                    "client_message_id": str(uuid4()),
                },
            )
            assert response.status_code == 202
            conversation_id = int(response.json()["conversation"]["id"])
            fatal_turn_id = int(response.json()["turn"]["id"])
            store = ConversationEventStore(
                plan11_redis,
                conversation_id=conversation_id,
                turn_id=fatal_turn_id,
                event_ttl_seconds=settings.events.redis_stream.ttl_seconds,
            )
            events, _ = await _read_until(
                store,
                predicate=lambda entry: entry.event == AgentEventType.LOOP_FAILED.value,
            )
            assert all(entry.data != "[DONE]" for entry in events)
            assert "private model failure" not in "".join(entry.data for entry in events)
            failed_envelope = AgentEventEnvelope.model_validate_json(events[-1].data)
            assert failed_envelope.turn_id == str(fatal_turn_id)

            conversation = await client.get(f"/api/v1/conversations/{conversation_id}")
            messages = await client.get(
                f"/api/v1/conversations/{conversation_id}/messages",
                params={"turn_id": str(fatal_turn_id)},
            )
            assert conversation.json()["agent_status"] == AgentStatus.FAILED.value
            assert conversation.json()["active_turn_id"] is None
            assert [item["role"] for item in messages.json()["items"]] == [
                "assistant",
                "tool",
            ]
            assert trace.entries == ["echo:kept"]


async def test_startup_recovery_precedes_ready_and_shutdown_repairs_task(
    plan11_settings: Settings,
    plan11_engine: AsyncEngine,
) -> None:
    settings = plan11_settings
    await _ensure_user(plan11_engine, user_id=1, display_name="Recovery User")
    external_factory = create_session_factory(plan11_engine)
    async with session_scope(external_factory) as session:
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        stale = await conversations.create_for_user(
            1,
            CreateConversation(title="Stale"),
        )
        request = await messages.create_user(
            1,
            stale.id,
            CreateUserMessage(
                sequence_no=1,
                content="Interrupted",
                client_message_id=uuid4(),
            ),
        )
        stale_turn = await turns.create_running(
            1,
            stale.id,
            CreateTurn(
                turn_no=1,
                request_message_id=request.id,
                provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
                model="fake-model",
            ),
        )
        await messages.create_assistant(
            1,
            stale.id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=request.id,
                turn_id=stale_turn.id,
                tool_calls=(
                    PersistedToolCall(
                        id="call-stale",
                        function=ToolCallFunction(
                            name="echo",
                            arguments='{"value":"stale"}',
                        ),
                    ),
                ),
            ),
        )
        assert await conversations.mark_running(1, stale.id) is not None

    tool_started = asyncio.Event()
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=60,
        default_max_output_bytes=10_000,
    )
    registry.register(
        barrier_tool(
            trace,
            name="echo",
            started=tool_started,
            release=asyncio.Event(),
        )
    )
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="shutdown-tool-response",
                calls=(
                    ScriptedToolCall(
                        id="call-shutdown",
                        name="echo",
                        argument_fragments=('{"value":"shutdown"}',),
                    ),
                ),
            ),
            ScriptedTextResponse(
                message_id="shutdown-final",
                chunks=("never reached",),
            ),
        )
    )
    app = create_app(
        settings,
        agent_runtime=_runtime(
            model,
            registry,
            completion_ids=("shutdown-tool", "shutdown-final"),
        ),
    )
    assert app.state.ready is False

    async with app.router.lifespan_context(app):
        assert app.state.ready is True
        async with external_factory() as session:
            recovered = await ConversationRepository(session).get_normal_for_user(
                1,
                stale.id,
            )
            recovered_messages = await MessageRepository(session).list_normal_for_conversation(
                1,
                stale.id,
                sequence_cursor=None,
                limit=10,
            )
        assert recovered is not None
        assert recovered.agent_status is AgentStatus.FAILED
        assert recovered.last_error_code == "server_restarted"
        assert [message.role.value for message in recovered_messages] == [
            "user",
            "assistant",
            "tool",
        ]
        assert recovered_messages[-1].tool_call_id == "call-stale"

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=str(settings.application.base_url),
        ) as client:
            await _authenticate_client(client)
            accepted = await client.post(
                "/api/v1/conversations",
                json={
                    "content": "Block until shutdown",
                    "client_message_id": str(uuid4()),
                },
            )
            assert accepted.status_code == 202
            conversation_id = int(accepted.json()["conversation"]["id"])
            await tool_started.wait()
            assert trace.entries == ["echo:start"]

    assert app.state.ready is False
    async with external_factory() as session:
        stopped = await ConversationRepository(session).get_normal_for_user(
            1,
            conversation_id,
        )
    assert stopped is not None
    assert stopped.agent_status is AgentStatus.FAILED
    assert stopped.last_error_code == "agent_cancelled"


async def test_turn_scoped_redis_sink_factory_never_crosses_conversations_or_turns(
    plan11_settings: Settings,
    plan11_redis: Redis,
) -> None:
    settings = plan11_settings
    sink_factory = RedisAgentEventSinkFactory(
        plan11_redis,
        event_ttl_seconds=settings.events.redis_stream.ttl_seconds,
        stream_maxlen=settings.events.redis_stream.maxlen,
    )
    await plan11_redis.xadd(
        "conversation:101:turn:1:events",
        {"event": "", "data": "old-turn-1"},
    )
    await plan11_redis.xadd(
        "conversation:202:turn:1:events",
        {"event": "", "data": "old-turn-1"},
    )
    barrier = asyncio.Barrier(2)

    async def write(conversation_id: int, request_message_id: int, turn_id: int) -> None:
        sink = sink_factory.for_context(
            AgentExecutionContext(
                user_id=1,
                conversation_id=conversation_id,
                request_message_id=request_message_id,
                turn_id=turn_id,
            )
        )
        await barrier.wait()
        await sink.append(
            OutboundStreamEvent(
                root=OutboundAgentEvent(
                    data=AgentEventEnvelope(
                        conversation_id=str(conversation_id),
                        turn_id=str(turn_id),
                        type=AgentEventType.LOOP_STARTED,
                        created_at=datetime(2026, 7, 26, tzinfo=UTC),
                        data=LoopStartedData(
                            provider="openai_chat_completions",
                            model="fake",
                        ),
                    )
                )
            )
        )
        await sink.append(OutboundStreamEvent(root=OutboundDone()))

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(write(101, 1001, 2))
        tasks.create_task(write(202, 2002, 2))

    for conversation_id in (101, 202):
        store = ConversationEventStore(
            plan11_redis,
            conversation_id=conversation_id,
            turn_id=2,
            event_ttl_seconds=settings.events.redis_stream.ttl_seconds,
        )
        entries = await store.read_after(
            RedisStreamId.parse("0-0"),
            block_milliseconds=1,
        )
        assert len(entries) == 2
        assert entries[0].event == AgentEventType.LOOP_STARTED.value
        assert f'"conversation_id":"{conversation_id}"' in entries[0].data
        assert '"turn_id":"2"' in entries[0].data
        assert entries[1].data == "[DONE]"
        assert await plan11_redis.xlen(f"conversation:{conversation_id}:turn:1:events") == 1


async def test_vertical_back_to_back_two_turns_with_usage_and_zero_reset_or_503(
    plan11_settings: Settings,
    plan11_engine: AsyncEngine,
    plan11_redis: Redis,
) -> None:
    del plan11_redis
    settings = plan11_settings.model_copy(
        update={
            "llm": plan11_settings.llm.model_copy(
                update={
                    "compatibility_profile": CompatibilityProfile.OPENAI,
                    "stream_usage": None,
                }
            )
        }
    )
    await _ensure_user(plan11_engine, user_id=1, display_name="BackToBack User")
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=5,
        default_max_output_bytes=10_000,
    )
    registry.register(successful_tool(trace))
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="turn1-step1-tool",
                calls=(
                    ScriptedToolCall(
                        id="call-turn1-echo",
                        name="echo",
                        argument_fragments=('{"value":', '"turn1"}'),
                    ),
                ),
                usage=ScriptedUsage(input_tokens=100, output_tokens=20),
            ),
            ScriptedTextResponse(
                message_id="turn1-step2-final",
                chunks=("Turn 1 ", "complete."),
                usage=ScriptedUsage(input_tokens=150, output_tokens=30),
            ),
            ScriptedTextResponse(
                message_id="turn2-step1-final",
                chunks=("Turn 2 ", "complete."),
                usage=ScriptedUsage(input_tokens=200, output_tokens=40),
            ),
        )
    )
    adapter = FakeChatModelAdapter(model, profile=CompatibilityProfile.OPENAI)
    runtime = AgentRuntimeComponents(
        provider_adapter=adapter,
        tool_registry=registry,
        tool_executor=registry.executor,
        completion_id_factory=SequenceCompletionIdFactory(
            ("b2b-turn1-tool", "b2b-turn1-final", "b2b-turn2-final")
        ),
        clock=FixedClock(),
        agent_factory=AgentFactory(),
    )
    app = create_app(settings, agent_runtime=runtime)

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=str(settings.application.base_url),
        ) as client:
            await _authenticate_client(client)

            turn1_submit = await client.post(
                "/api/v1/conversations",
                json={
                    "content": "Run turn 1 with tool",
                    "client_message_id": str(uuid4()),
                },
            )
            assert turn1_submit.status_code == 202
            conversation_id = int(turn1_submit.json()["conversation"]["id"])
            turn1_id = turn1_submit.json()["turn"]["id"]
            turn1_events_url = turn1_submit.json()["turn"]["events_url"]
            assert turn1_submit.json()["turn"]["turn_no"] == "1"
            assert turn1_submit.json()["conversation"]["active_turn_id"] == turn1_id

            sse1 = await client.get(
                turn1_events_url,
                params={"after": "0-0"},
            )
            assert sse1.status_code == 200
            assert "agent.stream.reset" not in sse1.text
            assert "agent.loop.completed" in sse1.text
            assert sse1.text.count("data: [DONE]") == 1
            assert "Turn 1 " in sse1.text
            assert f'"turn_id":"{turn1_id}"' in sse1.text
            assert '"model_calls":2' in sse1.text
            assert '"tool_calls":1' in sse1.text

            turn2_submit = await client.post(
                "/api/v1/conversations",
                json={
                    "conversation_id": str(conversation_id),
                    "content": "Immediately run turn 2",
                    "client_message_id": str(uuid4()),
                },
            )
            assert turn2_submit.status_code == 202
            turn2_id = turn2_submit.json()["turn"]["id"]
            turn2_events_url = turn2_submit.json()["turn"]["events_url"]
            assert turn2_id != turn1_id
            assert turn2_submit.json()["turn"]["turn_no"] == "2"
            assert turn2_submit.json()["turn"]["parent_turn_id"] == turn1_id

            sse2 = await client.get(
                turn2_events_url,
                params={"after": "0-0"},
            )
            assert sse2.status_code == 200
            assert "agent.stream.reset" not in sse2.text
            assert "agent.loop.completed" in sse2.text
            assert sse2.text.count("data: [DONE]") == 1
            assert "Turn 2 " in sse2.text
            assert f'"turn_id":"{turn2_id}"' in sse2.text
            assert '"model_calls":1' in sse2.text
            assert '"tool_calls":0' in sse2.text

            turns_response = await client.get(
                f"/api/v1/conversations/{conversation_id}/turns"
            )
            assert turns_response.status_code == 200
            assert "total_usage" not in turns_response.json()
            turns = TurnListResponse.model_validate(turns_response.json())
            assert len(turns.items) == 2
            assert turns.next_cursor is None
            assert turns.next_cursor is None
            assert turns.active_turn_id is None

            first_turn, second_turn = turns.items
            assert first_turn.id == turn1_id
            assert first_turn.turn_no == "1"
            assert first_turn.parent_turn_id is None
            assert first_turn.turn_status is TurnStatus.COMPLETED
            assert first_turn.model_calls == 2
            assert first_turn.tool_calls == 1
            assert first_turn.final_message_id is not None
            assert first_turn.user_message.content == "Run turn 1 with tool"
            assert first_turn.final_message is not None
            assert first_turn.final_message.content == "Turn 1 complete."
            assert first_turn.first_token_at is not None
            assert first_turn.finished_at is not None
            assert first_turn.usage == TurnUsageResponse(
                input_tokens=250,
                output_tokens=50,
                total_tokens=300,
            )

            assert second_turn.id == turn2_id
            assert second_turn.turn_no == "2"
            assert second_turn.parent_turn_id == turn1_id
            assert second_turn.turn_status is TurnStatus.COMPLETED
            assert second_turn.model_calls == 1
            assert second_turn.tool_calls == 0
            assert second_turn.final_message_id is not None
            assert second_turn.user_message.content == "Immediately run turn 2"
            assert second_turn.final_message is not None
            assert second_turn.final_message.content == "Turn 2 complete."
            assert second_turn.first_token_at is not None
            assert second_turn.finished_at is not None
            assert second_turn.usage == TurnUsageResponse(
                input_tokens=200,
                output_tokens=40,
                total_tokens=240,
            )

            assert trace.entries == ["echo:turn1"]
            assert len(adapter.created_with) == 2
            assert all(config.stream_usage is True for config in adapter.created_with)


def cast_session_factory(app: FastAPI) -> AsyncSessionFactory:
    return cast(AsyncSessionFactory, app.state.session_factory)
