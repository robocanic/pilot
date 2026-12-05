"""Pure Redis cursor, turn-scoped sink, cold-start SSE, and wire contract tests."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import cast

import pytest
from backend.app.agent import (
    AgentExecutionContext,
    BaseConversationStreamAccess,
    OutboundStreamEvent,
    TurnStatus,
    TurnStreamState,
)
from backend.app.api.dependencies import RedisAgentEventSinkFactory
from backend.app.schemas import (
    AgentEventEnvelope,
    AgentEventType,
    ChatCompletionChoice,
    ChatCompletionDelta,
    OpenAIChatCompletionChunk,
    StreamResetReason,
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
    select_stream_cursor,
    serialize_sse_event,
)
from redis.asyncio import Redis


class _FakeStreamPipeline:
    """Minimal async pipeline supporting xadd + expire for FakeStreamRedis."""

    def __init__(self, redis: FakeStreamRedis) -> None:
        self._redis = redis
        self._ops: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    async def __aenter__(self) -> _FakeStreamPipeline:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> None:
        self._ops.append(("xadd", (name, fields), {"maxlen": maxlen, "approximate": approximate}))

    def expire(self, name: str, time: int) -> None:
        self._ops.append(("expire", (name, time), {}))

    async def execute(self) -> list[object]:
        results: list[object] = []
        for op, args, kwargs in self._ops:
            if op == "xadd":
                name, fields = args
                assert isinstance(name, str) and isinstance(fields, dict)
                maxlen = kwargs["maxlen"]
                assert maxlen is None or isinstance(maxlen, int)
                results.append(
                    await self._redis.xadd(
                        name,
                        fields,
                        maxlen=maxlen,
                        approximate=bool(kwargs["approximate"]),
                    )
                )
            elif op == "expire":
                name, ttl = args
                assert isinstance(name, str) and isinstance(ttl, int)
                results.append(await self._redis.expire(name, ttl))
        return results


class FakeStreamRedis:
    """In-memory async Redis subset supporting turn-isolated Streams and blocking XREAD."""

    def __init__(self) -> None:
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.ttls: dict[str, int] = {}
        self._seq = 0
        self._notify: dict[str, asyncio.Event] = {}
        self.xread_started = asyncio.Event()
        self.xread_blocks: list[int | None] = []

    def pipeline(self, *, transaction: bool = False) -> _FakeStreamPipeline:
        del transaction
        return _FakeStreamPipeline(self)

    async def xadd(
        self,
        name: str,
        fields: dict[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        del approximate
        self._seq += 1
        stream_id = f"1000-{self._seq}"
        entries = self.streams.setdefault(name, [])
        entries.append((stream_id, dict(fields)))
        if maxlen is not None and len(entries) > maxlen:
            del entries[: len(entries) - maxlen]
        event = self._notify.get(name)
        if event is not None:
            event.set()
        return stream_id

    async def expire(self, name: str, time: int) -> bool:
        if name not in self.streams:
            return False
        self.ttls[name] = time
        return True

    async def exists(self, name: str) -> int:
        return 1 if name in self.streams else 0

    async def xrange(
        self,
        name: str,
        min: str = "-",
        max: str = "+",
        count: int | None = None,
    ) -> list[tuple[str, dict[str, str]]]:
        del min, max
        entries = list(self.streams.get(name, ()))
        if count is not None:
            entries = entries[:count]
        return entries

    async def xrevrange(
        self,
        name: str,
        max: str = "+",
        min: str = "-",
        count: int | None = None,
    ) -> list[tuple[str, dict[str, str]]]:
        del min, max
        entries = list(reversed(self.streams.get(name, ())))
        if count is not None:
            entries = entries[:count]
        return entries

    async def xread(
        self,
        streams: dict[str, str],
        *,
        count: int | None = None,
        block: int | None = None,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        self.xread_started.set()
        self.xread_blocks.append(block)
        key, raw_cursor = next(iter(streams.items()))
        cursor = RedisStreamId.parse(raw_cursor)

        def _collect() -> list[tuple[str, dict[str, str]]]:
            matched = [
                (sid, fields)
                for sid, fields in self.streams.get(key, ())
                if RedisStreamId.parse(sid).is_after(cursor)
            ]
            if count is not None:
                matched = matched[:count]
            return matched

        result = _collect()
        if result or not block:
            return [(key, result)] if result else []

        waiter = self._notify.setdefault(key, asyncio.Event())
        waiter.clear()
        try:
            await asyncio.wait_for(waiter.wait(), timeout=block / 1000)
        except TimeoutError:
            return []
        result = _collect()
        return [(key, result)] if result else []


class FakeConversationStreamAccess(BaseConversationStreamAccess):
    def __init__(self, state: TurnStreamState | None) -> None:
        self.state = state

    async def get_turn_stream_state(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        if (
            self.state is None
            or self.state.user_id != user_id
            or self.state.conversation_id != conversation_id
            or self.state.turn_id != turn_id
        ):
            return None
        return self.state


def _chunk_event(content: str = "hello") -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate(
        {
            "kind": "chat_completion",
            "data": OpenAIChatCompletionChunk(
                id="chatcmpl-test",
                created=1,
                model="test-model",
                choices=(
                    ChatCompletionChoice(
                        delta=ChatCompletionDelta(role="assistant", content=content)
                    ),
                ),
            ),
        }
    )


def _started_event(
    *,
    conversation_id: int = 123,
    turn_id: int = 789,
) -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate(
        {
            "kind": "agent_event",
            "data": AgentEventEnvelope(
                conversation_id=str(conversation_id),
                turn_id=str(turn_id),
                type=AgentEventType.LOOP_STARTED,
                created_at=datetime(2026, 7, 25, tzinfo=UTC),
                data=LoopStartedData(provider="custom", model="test-model"),
            ),
        }
    )


def _completed_event(
    *,
    conversation_id: int = 123,
    turn_id: int = 789,
    final_message_id: int = 459,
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
                    final_message_id=str(final_message_id),
                    usage=TurnUsageResponse(
                        input_tokens=10,
                        output_tokens=5,
                        total_tokens=15,
                    ),
                    model_calls=1,
                    tool_calls=0,
                    first_token_at=ts,
                    finished_at=ts,
                ),
            ),
        }
    )


def _failed_event(
    *,
    conversation_id: int = 123,
    turn_id: int = 789,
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
                    code="agent_execution_failed",
                    message="Agent failed.",
                    usage=None,
                    model_calls=1,
                    tool_calls=0,
                    first_token_at=None,
                    finished_at=ts,
                ),
            ),
        }
    )


def _done_event() -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate({"kind": "done", "data": "[DONE]"})


def test_redis_stream_ids_are_compared_numerically() -> None:
    assert RedisStreamId.parse("10-0").is_after(RedisStreamId.parse("9-999"))
    assert RedisStreamId.parse("10-10").is_after(RedisStreamId.parse("10-2"))
    assert str(RedisStreamId.parse("123-4")) == "123-4"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "1",
        "1-2-3",
        "-1-0",
        "1--1",
        "01-0",
        "1-00",
        "a-1",
        f"{'1' * 65}-0",
    ],
)
def test_redis_stream_id_rejects_invalid_or_noncanonical_values(value: str) -> None:
    with pytest.raises(ValueError):
        RedisStreamId.parse(value)


def test_cursor_selection_uses_the_newer_numeric_id() -> None:
    assert select_stream_cursor("9-999", "10-0") == RedisStreamId.parse("10-0")
    assert select_stream_cursor(None, None) == RedisStreamId.parse("0-0")


def test_default_message_wire_omits_event_line() -> None:
    chunk = _chunk_event().root.data
    assert isinstance(chunk, OpenAIChatCompletionChunk)
    wire = serialize_sse_event(
        RedisStreamEntry(
            id=RedisStreamId.parse("12-0"),
            event="",
            data=chunk.model_dump_json(),
        )
    )

    assert wire.startswith("id: 12-0\ndata: {")
    assert "\nevent:" not in wire
    assert wire.endswith("\n\n")


def test_agent_wire_includes_named_event() -> None:
    envelope = AgentEventEnvelope(
        conversation_id="123",
        turn_id="789",
        type=AgentEventType.LOOP_STARTED,
        created_at=datetime(2026, 7, 25, tzinfo=UTC),
        data=LoopStartedData(provider="custom", model="test-model"),
    )
    wire = serialize_sse_event(
        RedisStreamEntry(
            id=RedisStreamId.parse("12-1"),
            event=AgentEventType.LOOP_STARTED.value,
            data=envelope.model_dump_json(),
        )
    )

    assert "event: agent.loop.started\n" in wire
    assert "id: 12-1\n" in wire
    assert '"turn_id":"789"' in wire
    assert "request_message_id" not in wire


def test_heartbeat_has_no_business_id() -> None:
    assert ": ping\n\n".startswith(":")
    assert "id:" not in ": ping\n\n"


@pytest.mark.asyncio
async def test_sink_factory_and_turn_key_validation() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    factory = RedisAgentEventSinkFactory(
        redis,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    context = AgentExecutionContext(
        user_id=91,
        conversation_id=123,
        request_message_id=456,
        turn_id=789,
    )
    sink = factory.for_context(context)
    await sink.append(_started_event(conversation_id=123, turn_id=789))

    assert "conversation:123:turn:789:events" in fake_redis.streams
    assert fake_redis.ttls["conversation:123:turn:789:events"] == 120
    assert not hasattr(ConversationEventStore, "clear")

    with pytest.raises(ValueError, match="turn_id"):
        await sink.append(_started_event(conversation_id=123, turn_id=790))

    with pytest.raises(ValueError, match="conversation_id"):
        await sink.append(_started_event(conversation_id=124, turn_id=789))

    with pytest.raises(ValueError, match="cold_start_max_heartbeats"):
        ConversationStreamingService(
            redis,
            FakeConversationStreamAccess(None),
            heartbeat_seconds=0.05,
            event_ttl_seconds=120,
            cold_start_max_heartbeats=0,
        )


@pytest.mark.asyncio
async def test_sse_waits_for_cold_start_turn_stream_instead_of_resetting() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.RUNNING,
    )
    access = FakeConversationStreamAccess(state)
    service = ConversationStreamingService(
        redis,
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
    await asyncio.wait_for(fake_redis.xread_started.wait(), timeout=1.0)

    sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=789,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_started_event())
    await sink.append(_chunk_event("cold-start-ok"))
    await sink.append(_completed_event())
    await sink.append(_done_event())
    access.state = state.model_copy(update={"turn_status": TurnStatus.COMPLETED})

    frames = await asyncio.wait_for(reader_task, timeout=2.0)
    business_frames = [frame for frame in frames if not frame.startswith(":")]

    assert not any("agent.stream.reset" in frame for frame in frames)
    assert len(business_frames) == 4
    assert "event: agent.loop.started\n" in business_frames[0]
    assert "cold-start-ok" in business_frames[1]
    assert "event: agent.loop.completed\n" in business_frames[2]
    assert "data: [DONE]\n\n" in business_frames[3]


@pytest.mark.asyncio
async def test_sse_cold_start_exceeding_max_heartbeats_emits_stream_missing() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.RUNNING,
    )
    service = ConversationStreamingService(
        redis,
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
    assert f'"reason":"{StreamResetReason.STREAM_MISSING.value}"' in frames[-1]
    assert '"turn_id":"789"' in frames[-1]
    assert "request_message_id" not in frames[-1]


@pytest.mark.asyncio
async def test_sse_nonzero_cursor_with_missing_stream_emits_stream_missing_immediately() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.RUNNING,
    )
    service = ConversationStreamingService(
        redis,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.5,
        event_ttl_seconds=120,
        cold_start_max_heartbeats=4,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("1-0"),
        )
    ]

    assert len(frames) == 1
    assert f'"reason":"{StreamResetReason.STREAM_MISSING.value}"' in frames[0]
    assert '"turn_id":"789"' in frames[0]


@pytest.mark.asyncio
async def test_sse_turn_2_never_reads_retained_turn_1_stream() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    turn_1_sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=789,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await turn_1_sink.append(_started_event(turn_id=789))
    await turn_1_sink.append(_chunk_event("turn-1-body"))
    await turn_1_sink.append(_completed_event(turn_id=789))
    await turn_1_sink.append(_done_event())

    state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=790,
        turn_status=TurnStatus.RUNNING,
    )
    access = FakeConversationStreamAccess(state)
    service = ConversationStreamingService(
        redis,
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
    await asyncio.wait_for(fake_redis.xread_started.wait(), timeout=1.0)

    turn_2_sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=790,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await turn_2_sink.append(_started_event(turn_id=790))
    await turn_2_sink.append(_chunk_event("turn-2-body"))
    await turn_2_sink.append(_completed_event(turn_id=790, final_message_id=461))
    await turn_2_sink.append(_done_event())
    access.state = state.model_copy(update={"turn_status": TurnStatus.COMPLETED})

    frames = await asyncio.wait_for(reader_task, timeout=2.0)

    assert "conversation:123:turn:789:events" in fake_redis.streams
    assert not any("turn-1-body" in frame for frame in frames)
    assert not any('"turn_id":"789"' in frame for frame in frames)
    assert not any("agent.stream.reset" in frame for frame in frames)
    assert any("turn-2-body" in frame for frame in frames)
    agent_frames = [frame for frame in frames if "event: agent." in frame]
    assert len(agent_frames) == 2
    assert all('"turn_id":"790"' in frame for frame in agent_frames)


@pytest.mark.asyncio
async def test_sse_fixed_turn_stream_stays_isolated_when_newer_turn_starts() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    turn_1_sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=789,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await turn_1_sink.append(_started_event(turn_id=789))
    await turn_1_sink.append(_chunk_event("turn-1-only"))
    await turn_1_sink.append(_completed_event(turn_id=789))
    await turn_1_sink.append(_done_event())

    # Turn 2 has already started and written events on the same conversation.
    turn_2_sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=790,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await turn_2_sink.append(_started_event(turn_id=790))
    await turn_2_sink.append(_chunk_event("turn-2-should-never-leak"))

    turn_1_state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.COMPLETED,
    )
    service = ConversationStreamingService(
        redis,
        FakeConversationStreamAccess(turn_1_state),
        heartbeat_seconds=0.05,
        event_ttl_seconds=120,
    )

    frames = [
        frame
        async for frame in service.stream(
            state=turn_1_state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]

    assert not any("agent.stream.reset" in frame for frame in frames)
    assert not any("turn-2-should-never-leak" in frame for frame in frames)
    assert any("turn-1-only" in frame for frame in frames)
    assert any("data: [DONE]\n\n" in frame for frame in frames)


@pytest.mark.asyncio
async def test_sse_stream_disappearing_after_first_event_resets_without_cold_start_grace() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=789,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_started_event())

    state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.RUNNING,
    )
    service = ConversationStreamingService(
        redis,
        FakeConversationStreamAccess(state),
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
        cold_start_max_heartbeats=4,
    )

    subscription = service.stream(
        state=state,
        cursor=RedisStreamId.parse("0-0"),
    )
    first_frame = await anext(subscription)
    assert "event: agent.loop.started\n" in first_frame

    # Simulate TTL expiration after first event has already been delivered.
    fake_redis.streams.pop("conversation:123:turn:789:events")
    remaining = [frame async for frame in subscription]

    assert len(remaining) == 1
    assert f'"reason":"{StreamResetReason.STREAM_MISSING.value}"' in remaining[0]
    assert '"turn_id":"789"' in remaining[0]


@pytest.mark.asyncio
async def test_sse_cold_start_failing_before_first_event_emits_terminal_stream_missing() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.RUNNING,
    )
    access = FakeConversationStreamAccess(state)
    service = ConversationStreamingService(
        redis,
        access,
        heartbeat_seconds=0.01,
        event_ttl_seconds=120,
        cold_start_max_heartbeats=4,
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
    await asyncio.wait_for(fake_redis.xread_started.wait(), timeout=1.0)
    access.state = state.model_copy(update={"turn_status": TurnStatus.FAILED})

    frames = await asyncio.wait_for(reader_task, timeout=2.0)

    assert len(frames) == 1
    assert f'"reason":"{StreamResetReason.TERMINAL_STREAM_MISSING.value}"' in frames[0]
    assert '"turn_id":"789"' in frames[0]


class SequencedConversationStreamAccess(BaseConversationStreamAccess):
    """Return a scripted sequence of states across successive stream checks."""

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
async def test_sse_drains_pending_done_promptly_without_heartbeat_stall_or_stray_ping() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=789,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_started_event())
    await sink.append(_chunk_event("final-body"))
    await sink.append(_completed_event())
    await sink.append(_done_event())

    running_state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.RUNNING,
    )
    completed_state = running_state.model_copy(update={"turn_status": TurnStatus.COMPLETED})
    access = SequencedConversationStreamAccess((running_state, completed_state))
    service = ConversationStreamingService(
        redis,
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
    assert fake_redis.xread_blocks == [12000, 25]
    assert not any(frame == ": ping\n\n" for frame in frames)
    assert not any("agent.stream.reset" in frame for frame in frames)
    assert len(frames) == 4
    assert "event: agent.loop.started\n" in frames[0]
    assert "final-body" in frames[1]
    assert "event: agent.loop.completed\n" in frames[2]
    assert "data: [DONE]\n\n" in frames[3]


@pytest.mark.asyncio
async def test_sse_closes_immediately_after_loop_failed_without_heartbeat_stall() -> None:
    fake_redis = FakeStreamRedis()
    redis = cast(Redis, fake_redis)
    sink = RedisAgentEventSink(
        redis,
        conversation_id=123,
        turn_id=789,
        event_ttl_seconds=120,
        stream_maxlen=100,
    )
    await sink.append(_started_event())
    await sink.append(_failed_event())

    failed_state = TurnStreamState(
        user_id=91,
        conversation_id=123,
        turn_id=789,
        turn_status=TurnStatus.FAILED,
    )
    access = FakeConversationStreamAccess(failed_state)
    service = ConversationStreamingService(
        redis,
        access,
        heartbeat_seconds=15.0,
        event_ttl_seconds=120,
    )

    started_at = time.monotonic()
    frames = await asyncio.wait_for(
        _collect_stream(service, failed_state),
        timeout=1.0,
    )
    elapsed = time.monotonic() - started_at

    assert elapsed < 0.5
    assert len(fake_redis.xread_blocks) == 1
    assert len(frames) == 2
    assert "event: agent.loop.started\n" in frames[0]
    assert "event: agent.loop.failed\n" in frames[1]


async def _collect_stream(
    service: ConversationStreamingService,
    state: TurnStreamState,
) -> list[str]:
    return [
        frame
        async for frame in service.stream(
            state=state,
            cursor=RedisStreamId.parse("0-0"),
        )
    ]
