"""Real Redis validation for append, replay, retention, cold-start, and reset behavior."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
import pytest_asyncio
from _pytest.monkeypatch import MonkeyPatch
from backend.app.agent import (
    AgentExecutionContext,
    BaseConversationStreamAccess,
    OutboundStreamEvent,
    TurnStatus,
    TurnStreamState,
)
from backend.app.api.dependencies import RedisAgentEventSinkFactory
from backend.app.api.v1 import build_events_router
from backend.app.auth import CsrfToken, SessionKeyDigest, SessionToken
from backend.app.common.config import Settings
from backend.app.db import RecordStatus, UserRecord, UserRole
from backend.app.schemas import (
    AgentEventEnvelope,
    AgentEventType,
    OpenAIChatCompletionChunk,
)
from backend.app.schemas.sse import (
    LoopCompletedData,
    LoopFailedData,
    LoopStartedData,
    TurnUsageResponse,
)
from backend.app.services import (
    ConversationEventStore,
    ConversationStreamingService,
    RedisAgentEventSink,
    RedisStreamEntry,
    RedisStreamId,
)
from backend.app.services.authentication import AuthenticatedSession
from backend.tests.support.streaming import FixtureEventProducer
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from pydantic import JsonValue, TypeAdapter
from redis.asyncio import Redis

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
TEST_CONVERSATION_ID = 123
TEST_REQUEST_MESSAGE_ID = 456
TEST_TURN_ID = 789
TEST_REQUEST_MESSAGE_2_ID = 460
TEST_TURN_2_ID = 790
SSE_GOLDEN_PATH = Path(__file__).parents[3] / "docs" / "contracts" / "phase1" / "sse-golden.json"


def _turn_stream_key(conversation_id: int, turn_id: int) -> str:
    return f"conversation:{conversation_id}:turn:{turn_id}:events"


class FakeConversationStreamAccess(BaseConversationStreamAccess):
    def __init__(self, state: TurnStreamState | None) -> None:
        self.state = state
        self.calls: list[tuple[int, int, int]] = []

    async def get_turn_stream_state(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        self.calls.append((user_id, conversation_id, turn_id))
        if self.state is None or self.state.user_id != user_id:
            return None
        if self.state.conversation_id != conversation_id or self.state.turn_id != turn_id:
            return None
        return self.state


@pytest_asyncio.fixture
async def redis_client() -> AsyncIterator[Redis]:
    client = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    await cast(Awaitable[bool], client.ping())
    yield client
    await client.aclose()


def _started_event(
    *,
    conversation_id: int = TEST_CONVERSATION_ID,
    turn_id: int = TEST_TURN_ID,
) -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate(
        {
            "kind": "agent_event",
            "data": AgentEventEnvelope(
                conversation_id=str(conversation_id),
                turn_id=str(turn_id),
                type=AgentEventType.LOOP_STARTED,
                created_at=datetime(2026, 7, 25, tzinfo=UTC),
                data=LoopStartedData(provider="custom", model="scripted-test-model"),
            ),
        }
    )


def _text_chunk_event() -> OutboundStreamEvent:
    fixture = TypeAdapter(dict[str, JsonValue]).validate_json(
        SSE_GOLDEN_PATH.read_text(encoding="utf-8")
    )
    chunk = OpenAIChatCompletionChunk.model_validate(fixture["text_chunk"])
    return OutboundStreamEvent.model_validate({"kind": "chat_completion", "data": chunk})


def _completed_event(
    *,
    conversation_id: int = TEST_CONVERSATION_ID,
    turn_id: int = TEST_TURN_ID,
    final_message_id: str = "459",
) -> OutboundStreamEvent:
    ts = datetime(2026, 7, 25, tzinfo=UTC)
    return OutboundStreamEvent.model_validate(
        {
            "kind": "agent_event",
            "data": AgentEventEnvelope(
                conversation_id=str(conversation_id),
                turn_id=str(turn_id),
                type=AgentEventType.LOOP_COMPLETED,
                created_at=ts,
                data=LoopCompletedData(
                    final_message_id=final_message_id,
                    usage=TurnUsageResponse(
                        input_tokens=120,
                        output_tokens=45,
                        total_tokens=165,
                    ),
                    model_calls=2,
                    tool_calls=1,
                    first_token_at=ts,
                    finished_at=ts,
                ),
            ),
        }
    )


def _done_event() -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate({"kind": "done", "data": "[DONE]"})


def _events() -> tuple[OutboundStreamEvent, ...]:
    fixture = TypeAdapter(dict[str, JsonValue]).validate_json(
        SSE_GOLDEN_PATH.read_text(encoding="utf-8")
    )
    chunk = OpenAIChatCompletionChunk.model_validate(fixture["text_chunk"])
    assistant_persisted = AgentEventEnvelope.model_validate(fixture["assistant_persisted"])
    tool_persisted = AgentEventEnvelope.model_validate(fixture["tool_persisted"])
    completed = AgentEventEnvelope.model_validate(fixture["loop_completed"])
    return (
        OutboundStreamEvent.model_validate({"kind": "chat_completion", "data": chunk}),
        OutboundStreamEvent.model_validate({"kind": "agent_event", "data": assistant_persisted}),
        OutboundStreamEvent.model_validate({"kind": "agent_event", "data": tool_persisted}),
        OutboundStreamEvent.model_validate({"kind": "agent_event", "data": completed}),
        _done_event(),
    )


def _failed_event(
    *,
    conversation_id: int = TEST_CONVERSATION_ID,
    turn_id: int = TEST_TURN_ID,
) -> OutboundStreamEvent:
    ts = datetime(2026, 7, 25, tzinfo=UTC)
    return OutboundStreamEvent.model_validate(
        {
            "kind": "agent_event",
            "data": AgentEventEnvelope(
                conversation_id=str(conversation_id),
                turn_id=str(turn_id),
                type=AgentEventType.LOOP_FAILED,
                created_at=ts,
                data=LoopFailedData(
                    code="agent_model_failed",
                    message="The model call failed.",
                    usage=None,
                    model_calls=1,
                    tool_calls=0,
                    first_token_at=None,
                    finished_at=ts,
                ),
            ),
        }
    )


def _parse_agent_envelope(frame: str) -> AgentEventEnvelope:
    data_lines = [line[len("data: ") :] for line in frame.splitlines() if line.startswith("data: ")]
    return AgentEventEnvelope.model_validate_json("\n".join(data_lines))


@pytest.mark.asyncio
async def test_real_redis_append_ttl_and_exclusive_replay(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        turn_id=turn_id,
        event_ttl_seconds=120,
    )
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        ids = await FixtureEventProducer(sink, _events()).produce()

        assert len(ids) == 5
        assert 0 < await redis_client.ttl(key) <= 120
        replay = await store.read_after(RedisStreamId.parse(ids[0]), block_milliseconds=1)
        assert [entry.event for entry in replay] == [
            "agent.message.persisted",
            "agent.message.persisted",
            "agent.loop.completed",
            "",
        ]
        assert sum(entry.data == "[DONE]" for entry in replay) == 1
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_disconnect_does_not_cancel_the_producer(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    store = ConversationEventStore(
        redis_client,
        conversation_id=conversation_id,
        turn_id=turn_id,
        event_ttl_seconds=120,
    )
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        producer = FixtureEventProducer(sink, _events())
        first = await producer.produce(stop=1)

        access = FakeConversationStreamAccess(
            TurnStreamState(
                user_id=91,
                conversation_id=conversation_id,
                turn_id=turn_id,
                turn_status=TurnStatus.RUNNING,
            )
        )
        service = ConversationStreamingService(
            redis_client,
            access,
            heartbeat_seconds=0.05,
            event_ttl_seconds=120,
        )
        assert access.state is not None
        subscription = service.stream(
            state=access.state,
            cursor=RedisStreamId.parse("0-0"),
        )
        first_wire = await anext(subscription)
        assert isinstance(subscription, AsyncGenerator)
        await subscription.aclose()
        remaining = await producer.produce(start=1)

        assert "chatcmpl_agent_01" in first_wire
        assert len(remaining) == 4
        replay = await store.read_after(RedisStreamId.parse(first[0]), block_milliseconds=1)
        assert len(replay) == 4
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_stream_stops_at_passive_session_revalidation_boundary(
    redis_client: Redis,
) -> None:
    key = _turn_stream_key(TEST_CONVERSATION_ID, TEST_TURN_ID)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=TEST_CONVERSATION_ID,
            turn_id=TEST_TURN_ID,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        await sink.append(_events()[0])
        state = TurnStreamState(
            user_id=91,
            conversation_id=TEST_CONVERSATION_ID,
            turn_id=TEST_TURN_ID,
            turn_status=TurnStatus.RUNNING,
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
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_missing_and_expired_streams_emit_one_reset(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.RUNNING,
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
                cursor=RedisStreamId.parse("1-0"),
            )
        ]
        assert len(missing) == 1
        assert '"reason":"stream_missing"' in missing[0]
        assert f'"turn_id":"{turn_id}"' in missing[0]

        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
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
        assert f'"turn_id":"{turn_id}"' in expired[0]
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_sse_waits_for_cold_start_turn_stream_instead_of_resetting(
    redis_client: Redis,
    monkeypatch: MonkeyPatch,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sse_subscribed = asyncio.Event()
        original_read_after = ConversationEventStore.read_after

        async def observed_read_after(
            current_store: ConversationEventStore,
            cursor: RedisStreamId,
            *,
            block_milliseconds: int,
            count: int = 100,
        ) -> tuple[RedisStreamEntry, ...]:
            sse_subscribed.set()
            return await original_read_after(
                current_store,
                cursor,
                block_milliseconds=block_milliseconds,
                count=count,
            )

        monkeypatch.setattr(ConversationEventStore, "read_after", observed_read_after)

        state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.RUNNING,
        )
        access = FakeConversationStreamAccess(state)
        service = ConversationStreamingService(
            redis_client,
            access,
            heartbeat_seconds=0.5,
            event_ttl_seconds=120,
        )

        async def _collect() -> list[str]:
            return [
                frame
                async for frame in service.stream(
                    state=state,
                    cursor=RedisStreamId.parse("0-0"),
                )
            ]

        reader_task = asyncio.create_task(_collect())
        await asyncio.wait_for(sse_subscribed.wait(), timeout=2.0)

        factory = RedisAgentEventSinkFactory(
            redis_client,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        sink = factory.for_context(
            AgentExecutionContext(
                user_id=91,
                conversation_id=conversation_id,
                request_message_id=TEST_REQUEST_MESSAGE_ID,
                turn_id=turn_id,
            )
        )
        await FixtureEventProducer(
            sink,
            (
                _started_event(turn_id=turn_id),
                _text_chunk_event(),
                _completed_event(turn_id=turn_id),
                _done_event(),
            ),
        ).produce()
        access.state = state.model_copy(update={"turn_status": TurnStatus.COMPLETED})

        frames = await asyncio.wait_for(reader_task, timeout=3.0)
        business_frames = [frame for frame in frames if not frame.startswith(":")]

        assert not any("agent.stream.reset" in frame for frame in frames)
        assert len(business_frames) == 4
        assert "event: agent.loop.started\n" in business_frames[0]
        assert "chatcmpl_agent_01" in business_frames[1]
        assert "event: agent.loop.completed\n" in business_frames[2]
        assert "data: [DONE]\n\n" in business_frames[3]
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_sse_turn_2_never_reads_retained_turn_1_stream(
    redis_client: Redis,
    monkeypatch: MonkeyPatch,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_1_key = _turn_stream_key(conversation_id, TEST_TURN_ID)
    turn_2_key = _turn_stream_key(conversation_id, TEST_TURN_2_ID)
    await redis_client.delete(turn_1_key, turn_2_key)
    try:
        factory = RedisAgentEventSinkFactory(
            redis_client,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        turn_1_sink = factory.for_context(
            AgentExecutionContext(
                user_id=91,
                conversation_id=conversation_id,
                request_message_id=TEST_REQUEST_MESSAGE_ID,
                turn_id=TEST_TURN_ID,
            )
        )
        await FixtureEventProducer(
            turn_1_sink,
            (
                _started_event(turn_id=TEST_TURN_ID),
                _text_chunk_event(),
                _completed_event(turn_id=TEST_TURN_ID),
                _done_event(),
            ),
        ).produce()
        assert await redis_client.exists(turn_1_key) == 1

        sse_subscribed = asyncio.Event()
        original_read_after = ConversationEventStore.read_after

        async def observed_read_after(
            current_store: ConversationEventStore,
            cursor: RedisStreamId,
            *,
            block_milliseconds: int,
            count: int = 100,
        ) -> tuple[RedisStreamEntry, ...]:
            sse_subscribed.set()
            return await original_read_after(
                current_store,
                cursor,
                block_milliseconds=block_milliseconds,
                count=count,
            )

        monkeypatch.setattr(ConversationEventStore, "read_after", observed_read_after)

        turn_2_state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=TEST_TURN_2_ID,
            turn_status=TurnStatus.RUNNING,
        )
        access = FakeConversationStreamAccess(turn_2_state)
        service = ConversationStreamingService(
            redis_client,
            access,
            heartbeat_seconds=0.5,
            event_ttl_seconds=120,
        )

        async def _collect() -> list[str]:
            return [
                frame
                async for frame in service.stream(
                    state=turn_2_state,
                    cursor=RedisStreamId.parse("0-0"),
                )
            ]

        reader_task = asyncio.create_task(_collect())
        await asyncio.wait_for(sse_subscribed.wait(), timeout=2.0)

        turn_2_sink = factory.for_context(
            AgentExecutionContext(
                user_id=91,
                conversation_id=conversation_id,
                request_message_id=TEST_REQUEST_MESSAGE_2_ID,
                turn_id=TEST_TURN_2_ID,
            )
        )
        await FixtureEventProducer(
            turn_2_sink,
            (
                _started_event(turn_id=TEST_TURN_2_ID),
                _text_chunk_event(),
                _completed_event(
                    turn_id=TEST_TURN_2_ID,
                    final_message_id="461",
                ),
                _done_event(),
            ),
        ).produce()
        access.state = turn_2_state.model_copy(update={"turn_status": TurnStatus.COMPLETED})

        frames = await asyncio.wait_for(reader_task, timeout=3.0)
        assert await redis_client.exists(turn_1_key) == 1
        assert not any("agent.stream.reset" in frame for frame in frames)

        agent_frames = [frame for frame in frames if "event: agent." in frame]
        assert len(agent_frames) == 2
        for frame in agent_frames:
            envelope = _parse_agent_envelope(frame)
            assert envelope.turn_id == str(TEST_TURN_2_ID)
        assert sum("data: [DONE]\n\n" in frame for frame in frames) == 1
    finally:
        await redis_client.delete(turn_1_key, turn_2_key)


@pytest.mark.asyncio
async def test_sse_cold_start_timeout_emits_stream_missing_after_max_heartbeats(
    redis_client: Redis,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    state = TurnStreamState(
        user_id=91,
        conversation_id=conversation_id,
        turn_id=turn_id,
        turn_status=TurnStatus.RUNNING,
    )
    service = ConversationStreamingService(
        redis_client,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
        cold_start_max_heartbeats=2,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]

    assert frames[:-1] == [": ping\n\n", ": ping\n\n"]
    assert '"reason":"stream_missing"' in frames[-1]
    assert f'"turn_id":"{turn_id}"' in frames[-1]


@pytest.mark.asyncio
async def test_cross_user_access_is_rejected_before_redis_read(redis_client: Redis) -> None:
    access = FakeConversationStreamAccess(
        TurnStreamState(
            user_id=91,
            conversation_id=TEST_CONVERSATION_ID,
            turn_id=TEST_TURN_ID,
            turn_status=TurnStatus.RUNNING,
        )
    )
    service = ConversationStreamingService(
        redis_client,
        access,
        heartbeat_seconds=0.05,
        event_ttl_seconds=120,
    )

    assert (
        await service.get_state(
            user_id=92,
            conversation_id=TEST_CONVERSATION_ID,
            turn_id=TEST_TURN_ID,
        )
        is None
    )
    assert access.calls == [(92, TEST_CONVERSATION_ID, TEST_TURN_ID)]


@pytest.mark.asyncio
async def test_heartbeat_maxlen_and_corrupt_reset(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        event = _events()[0]
        for _ in range(500):
            await sink.append(event)
        assert 0 < await redis_client.xlen(key) < 500

        state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.RUNNING,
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
        assert isinstance(subscription, AsyncGenerator)
        await subscription.aclose()

        await redis_client.delete(key)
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
        assert f'"turn_id":"{turn_id}"' in corrupt[0]
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
@pytest.mark.parametrize("turn_status", [TurnStatus.COMPLETED, TurnStatus.FAILED])
async def test_terminal_conversation_without_stream_emits_reset(
    redis_client: Redis,
    turn_status: TurnStatus,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    state = TurnStreamState(
        user_id=91,
        conversation_id=conversation_id,
        turn_id=turn_id,
        turn_status=turn_status,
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
    assert f'"turn_id":"{turn_id}"' in frames[0]


@pytest.mark.parametrize("turn_status", [TurnStatus.COMPLETED, TurnStatus.FAILED])
@pytest.mark.asyncio
async def test_terminal_conversation_with_only_prefix_emits_reset(
    redis_client: Redis,
    turn_status: TurnStatus,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        await sink.append(_events()[0])
        state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=turn_status,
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
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_legal_success_terminal_closes_without_an_extra_blocking_read(
    redis_client: Redis,
    monkeypatch: MonkeyPatch,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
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
        state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.COMPLETED,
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
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_legal_failure_terminal_closes_without_reset(redis_client: Redis) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        await sink.append(_events()[0])
        await sink.append(_failed_event())
        state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.FAILED,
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
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_events_router_replays_fixture_with_sse_headers(
    redis_client: Redis,
    settings: Settings,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        await FixtureEventProducer(sink, _events()).produce()
        state = TurnStreamState(
            user_id=1,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.COMPLETED,
        )
        service = ConversationStreamingService(
            redis_client,
            FakeConversationStreamAccess(state),
            heartbeat_seconds=0.01,
            event_ttl_seconds=120,
        )
        app = FastAPI()
        app.state.settings = settings
        fake_session = AuthenticatedSession(
            user=UserRecord(
                id=1,
                email="sse@example.com",
                display_name="SSE User",
                role=UserRole.USER,
                status=RecordStatus.NORMAL,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            ),
            token=SessionToken("A" * 43),
            key_digest=SessionKeyDigest("a" * 64),
            csrf_token=CsrfToken("B" * 43),
        )

        class _AlwaysValidAuthService:
            async def authenticate_passive(
                self,
                token: SessionToken,
            ) -> AuthenticatedSession:
                del token
                return fake_session

        app.state.authentication_service = _AlwaysValidAuthService()

        async def current_session(request: Request) -> AuthenticatedSession:
            del request
            return fake_session

        events_router = build_events_router(
            service,
            current_session_dependency=current_session,
        )
        app.include_router(events_router)

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                f"/api/v1/conversations/{conversation_id}/turns/{turn_id}/events",
                params={"after": "0-0"},
            )
            wrong_turn = await client.get(
                f"/api/v1/conversations/{conversation_id}/turns/{TEST_TURN_2_ID}/events",
                params={"after": "0-0"},
            )
            legacy_route = await client.get(
                f"/api/v1/conversations/{conversation_id}/events",
                params={"after": "0-0"},
            )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["x-accel-buffering"] == "no"
        assert response.text.count("data: [DONE]") == 1
        assert wrong_turn.status_code == 404
        assert legacy_route.status_code == 404
    finally:
        await redis_client.delete(key)


class SequencedConversationStreamAccess(BaseConversationStreamAccess):
    """Return a deterministic sequence of stream states across DB checks."""

    def __init__(self, states: tuple[TurnStreamState | None, ...]) -> None:
        self._states = list(states)
        self.calls = 0

    async def get_turn_stream_state(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        del user_id, conversation_id, turn_id
        self.calls += 1
        if len(self._states) > 1:
            return self._states.pop(0)
        return self._states[0]


@pytest.mark.asyncio
async def test_real_redis_pending_done_drains_promptly_under_production_heartbeat(
    redis_client: Redis,
) -> None:
    conversation_id = TEST_CONVERSATION_ID
    turn_id = TEST_TURN_ID
    key = _turn_stream_key(conversation_id, turn_id)
    await redis_client.delete(key)
    try:
        sink = RedisAgentEventSink(
            redis_client,
            conversation_id=conversation_id,
            turn_id=turn_id,
            event_ttl_seconds=120,
            stream_maxlen=100,
        )
        await FixtureEventProducer(
            sink,
            (
                _started_event(turn_id=turn_id),
                _text_chunk_event(),
                _completed_event(turn_id=turn_id),
                _done_event(),
            ),
        ).produce()

        running_state = TurnStreamState(
            user_id=91,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=TurnStatus.RUNNING,
        )
        completed_state = running_state.model_copy(update={"turn_status": TurnStatus.COMPLETED})
        access = SequencedConversationStreamAccess((running_state, completed_state))
        service = ConversationStreamingService(
            redis_client,
            access,
            heartbeat_seconds=15.0,
            event_ttl_seconds=120,
        )

        async def _collect() -> list[str]:
            return [
                frame
                async for frame in service.stream(
                    state=running_state,
                    cursor=RedisStreamId.parse("0-0"),
                )
            ]

        started_at = time.monotonic()
        frames = await asyncio.wait_for(_collect(), timeout=1.0)
        elapsed = time.monotonic() - started_at

        assert elapsed < 1.0
        assert access.calls == 2
        assert not any(frame == ": ping\n\n" for frame in frames)
        assert not any("agent.stream.reset" in frame for frame in frames)
        assert len(frames) == 4
        assert "event: agent.loop.started\n" in frames[0]
        assert "chatcmpl_agent_01" in frames[1]
        assert "event: agent.loop.completed\n" in frames[2]
        assert "data: [DONE]\n\n" in frames[3]
    finally:
        await redis_client.delete(key)
