"""Real Redis validation for append, replay, retention, and reset behavior."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from _pytest.monkeypatch import MonkeyPatch
from backend.app.agent import (
    AgentStatus,
    BaseConversationStreamAccess,
    ConversationStreamState,
    OutboundStreamEvent,
)
from backend.app.api.v1 import build_events_router
from backend.app.common.config import Settings
from backend.app.schemas import (
    AgentEventEnvelope,
    AgentEventType,
    OpenAIChatCompletionChunk,
)
from backend.app.schemas.sse import LoopCompletedData, LoopFailedData
from backend.app.services import (
    ConversationEventStore,
    ConversationStreamingService,
    RedisAgentEventSink,
    RedisStreamEntry,
    RedisStreamId,
)
from backend.tests.support.streaming import FixtureEventProducer
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from pydantic import JsonValue, TypeAdapter
from redis.asyncio import Redis

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
TEST_CONVERSATION_ID = 123
TEST_REQUEST_MESSAGE_ID = 456
SSE_GOLDEN_PATH = Path(__file__).parents[3] / "docs" / "contracts" / "phase1" / "sse-golden.json"


class FakeConversationStreamAccess(BaseConversationStreamAccess):
    def __init__(self, state: ConversationStreamState | None) -> None:
        self.state = state
        self.calls: list[tuple[int, int]] = []

    async def get_stream_state(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationStreamState | None:
        self.calls.append((user_id, conversation_id))
        if self.state is None or self.state.user_id != user_id:
            return None
        if self.state.conversation_id != conversation_id:
            return None
        return self.state


@pytest_asyncio.fixture
async def redis_client() -> AsyncIterator[Redis]:
    client = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.ping()
    yield client
    await client.aclose()


def _events() -> tuple[OutboundStreamEvent, ...]:
    fixture = TypeAdapter(dict[str, JsonValue]).validate_json(
        SSE_GOLDEN_PATH.read_text(encoding="utf-8")
    )
    chunk = OpenAIChatCompletionChunk.model_validate(fixture["text_chunk"])
    assistant_persisted = AgentEventEnvelope.model_validate(fixture["assistant_persisted"])
    tool_persisted = AgentEventEnvelope.model_validate(fixture["tool_persisted"])
    completed = AgentEventEnvelope(
        conversation_id=str(TEST_CONVERSATION_ID),
        request_message_id=str(TEST_REQUEST_MESSAGE_ID),
        type=AgentEventType.LOOP_COMPLETED,
        created_at=datetime(2026, 7, 25, tzinfo=UTC),
        data=LoopCompletedData(final_message_id="459"),
    )
    return (
        OutboundStreamEvent.model_validate({"kind": "chat_completion", "data": chunk}),
        OutboundStreamEvent.model_validate({"kind": "agent_event", "data": assistant_persisted}),
        OutboundStreamEvent.model_validate({"kind": "agent_event", "data": tool_persisted}),
        OutboundStreamEvent.model_validate({"kind": "agent_event", "data": completed}),
        OutboundStreamEvent.model_validate({"kind": "done", "data": "[DONE]"}),
    )


def _failed_event() -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate(
        {
            "kind": "agent_event",
            "data": AgentEventEnvelope(
                conversation_id=str(TEST_CONVERSATION_ID),
                request_message_id=str(TEST_REQUEST_MESSAGE_ID),
                type=AgentEventType.LOOP_FAILED,
                created_at=datetime(2026, 7, 25, tzinfo=UTC),
                data=LoopFailedData(
                    code="agent_model_failed",
                    message="The model call failed.",
                ),
            ),
        }
    )


@pytest.mark.asyncio
async def test_real_redis_append_ttl_and_exclusive_replay(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    ids = await FixtureEventProducer(sink, _events()).produce()

    assert len(ids) == 5
    assert 0 < await redis_client.ttl(f"conversation:{conversation_id}:events") <= 120
    replay = await store.read_after(RedisStreamId.parse(ids[0]), block_milliseconds=1)
    assert [entry.event for entry in replay] == [
        "agent.message.persisted",
        "agent.message.persisted",
        "agent.loop.completed",
        "",
    ]
    assert sum(entry.data == "[DONE]" for entry in replay) == 1
    await store.clear()


@pytest.mark.asyncio
async def test_disconnect_does_not_cancel_the_producer(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    producer = FixtureEventProducer(sink, _events())
    first = await producer.produce(stop=1)

    access = FakeConversationStreamAccess(
        ConversationStreamState(
            user_id=91,
            conversation_id=conversation_id,
            request_message_id=TEST_REQUEST_MESSAGE_ID,
            agent_status=AgentStatus.RUNNING,
        )
    )
    service = ConversationStreamingService(
        redis_client,
        access,
        heartbeat_seconds=0.05,
        event_ttl_seconds=120,
    )
    subscription = service.stream(
        state=access.state,
        cursor=RedisStreamId.parse("0-0"),
    )
    first_wire = await anext(subscription)
    await subscription.aclose()
    remaining = await producer.produce(start=1)

    assert "chatcmpl_agent_01" in first_wire
    assert len(remaining) == 4
    replay = await store.read_after(RedisStreamId.parse(first[0]), block_milliseconds=1)
    assert len(replay) == 4
    await store.clear()


@pytest.mark.asyncio
async def test_stream_stops_at_passive_session_revalidation_boundary(
    redis_client: Redis,
) -> None:
    store = ConversationEventStore(
        redis_client,
        conversation_id=TEST_CONVERSATION_ID,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=TEST_CONVERSATION_ID,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_events()[0])
    state = ConversationStreamState(
        user_id=91,
        conversation_id=TEST_CONVERSATION_ID,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=AgentStatus.RUNNING,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.05,
        event_ttl_seconds=120,
    )
    valid = True
    checks = 0

    async def passive_session_is_valid() -> bool:
        nonlocal checks
        checks += 1
        return valid

    subscription = service.stream(
        state=state,
        cursor=RedisStreamId.parse("0-0"),
        passive_session_is_valid=passive_session_is_valid,
    )
    assert "chatcmpl_agent_01" in await anext(subscription)
    valid = False
    with pytest.raises(StopAsyncIteration):
        await anext(subscription)
    assert checks == 2
    await store.clear()


@pytest.mark.asyncio
async def test_missing_and_expired_streams_emit_one_reset(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    state = ConversationStreamState(
        user_id=91,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=AgentStatus.RUNNING,
    )
    access = FakeConversationStreamAccess(state)
    service = ConversationStreamingService(
        redis_client,
        access,
        heartbeat_seconds=0.05,
        event_ttl_seconds=120,
    )

    missing = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]
    assert len(missing) == 1
    assert '"reason":"stream_missing"' in missing[0]

    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_events()[0])
    expired = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("1-0"),
        )
    ]
    assert len(expired) == 1
    assert '"reason":"cursor_expired"' in expired[0]
    await store.clear()


@pytest.mark.asyncio
async def test_cross_user_access_is_rejected_before_redis_read(redis_client: Redis) -> None:
    access = FakeConversationStreamAccess(
        ConversationStreamState(
            user_id=91,
            conversation_id=TEST_CONVERSATION_ID,
            request_message_id=TEST_REQUEST_MESSAGE_ID,
            agent_status=AgentStatus.RUNNING,
        )
    )
    service = ConversationStreamingService(
        redis_client,
        access,
        heartbeat_seconds=0.05,
        event_ttl_seconds=120,
    )

    assert await service.get_state(user_id=92, conversation_id=TEST_CONVERSATION_ID) is None
    assert access.calls == [(92, TEST_CONVERSATION_ID)]


@pytest.mark.asyncio
async def test_heartbeat_maxlen_and_corrupt_reset(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    key = f"conversation:{conversation_id}:events"
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    event = _events()[0]
    for _ in range(500):
        await sink.append(event)
    assert 0 < await redis_client.xlen(key) < 500

    state = ConversationStreamState(
        user_id=91,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=AgentStatus.RUNNING,
    )
    access = FakeConversationStreamAccess(state)
    service = ConversationStreamingService(
        redis_client,
        access,
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
    )
    latest_id = (await redis_client.xrevrange(key, max="+", min="-", count=1))[0][0]
    subscription = service.stream(state=state, cursor=RedisStreamId.parse(latest_id))
    assert await anext(subscription) == ": ping\n\n"
    await subscription.aclose()

    await store.clear()
    await redis_client.xadd(key, {"event": "", "data": '{"not":"a chunk"}'})
    corrupt = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]
    assert len(corrupt) == 1
    assert '"reason":"corrupt_event"' in corrupt[0]
    await store.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_status", [AgentStatus.IDLE, AgentStatus.FAILED])
async def test_terminal_conversation_without_stream_emits_reset(
    redis_client: Redis,
    agent_status: AgentStatus,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    state = ConversationStreamState(
        user_id=91,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=agent_status,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]
    assert len(frames) == 1
    assert '"reason":"terminal_stream_missing"' in frames[0]


@pytest.mark.parametrize("agent_status", [AgentStatus.IDLE, AgentStatus.FAILED])
@pytest.mark.asyncio
async def test_terminal_conversation_with_only_prefix_emits_reset(
    redis_client: Redis,
    agent_status: AgentStatus,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_events()[0])
    state = ConversationStreamState(
        user_id=91,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=agent_status,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]

    assert any("chatcmpl_agent_01" in frame for frame in frames)
    assert sum('"reason":"terminal_stream_missing"' in frame for frame in frames) == 1
    await store.clear()


@pytest.mark.asyncio
async def test_legal_success_terminal_closes_without_an_extra_blocking_read(
    redis_client: Redis,
    monkeypatch: MonkeyPatch,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await FixtureEventProducer(sink, _events()).produce()
    original_read_after = ConversationEventStore.read_after
    read_calls = 0

    async def read_after_once(
        current_store: ConversationEventStore,
        cursor: RedisStreamId,
        *,
        block_milliseconds: int,
        count: int = 100,
    ) -> tuple[RedisStreamEntry, ...]:
        nonlocal read_calls
        read_calls += 1
        if read_calls > 1:
            pytest.fail("terminal [DONE] triggered another blocking Redis read")
        return await original_read_after(
            current_store,
            cursor,
            block_milliseconds=block_milliseconds,
            count=count,
        )

    monkeypatch.setattr(ConversationEventStore, "read_after", read_after_once)
    state = ConversationStreamState(
        user_id=91,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=AgentStatus.IDLE,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=15,
        event_ttl_seconds=120,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]

    assert sum("data: [DONE]" in frame for frame in frames) == 1
    assert not any("agent.stream.reset" in frame for frame in frames)
    assert read_calls == 1
    await store.clear()


@pytest.mark.asyncio
async def test_legal_failure_terminal_closes_without_reset(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_events()[0])
    await sink.append(_failed_event())
    state = ConversationStreamState(
        user_id=91,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=AgentStatus.FAILED,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]

    assert any("event: agent.loop.failed" in frame for frame in frames)
    assert not any("agent.stream.reset" in frame for frame in frames)
    assert not any("data: [DONE]" in frame for frame in frames)
    await store.clear()


@pytest.mark.asyncio
async def test_events_router_replays_fixture_with_sse_headers(
    redis_client: Redis,
    settings: Settings,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
    )
    await store.clear()
    sink = RedisAgentEventSink(
        redis_client,
        conversation_id=conversation_id,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await FixtureEventProducer(sink, _events()).produce()
    state = ConversationStreamState(
        user_id=1,
        conversation_id=conversation_id,
        request_message_id=TEST_REQUEST_MESSAGE_ID,
        agent_status=AgentStatus.IDLE,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
    )
    app = FastAPI()
    app.state.settings = settings

    async def current_user_id(request: Request) -> int:
        del request
        return 1

    events_router = build_events_router(
        service,
        current_session_dependency=current_user_id,
    )
    app.include_router(events_router)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            f"/api/v1/conversations/{conversation_id}/events",
            params={"after": "0-0"},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.text.count("data: [DONE]") == 1
    await store.clear()
