"""Redis Stream persistence and resumable SSE delivery."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import cast

from backend.app.agent import (
    AgentStatus,
    BaseAgentEventSink,
    BaseConversationStreamAccess,
    ConversationStreamState,
    OutboundStreamEvent,
)
from backend.app.schemas import (
    AgentEventEnvelope,
    AgentEventType,
    OpenAIChatCompletionChunk,
    StreamResetData,
    StreamResetReason,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis


class RedisStreamId(BaseModel):
    """Numerically comparable Redis Stream cursor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    milliseconds: int = Field(ge=0)
    sequence: int = Field(ge=0)

    @classmethod
    def parse(cls, value: str) -> RedisStreamId:
        """Parse the exact public Redis Stream ID representation."""
        if len(value) > 64:
            raise ValueError("Redis Stream ID is too long")
        parts = value.split("-")
        if len(parts) != 2 or any(not part.isascii() or not part.isdecimal() for part in parts):
            raise ValueError("Redis Stream ID must contain two non-negative integers")
        if any(len(part) > 1 and part.startswith("0") for part in parts):
            raise ValueError("Redis Stream ID must use canonical decimal integers")
        return cls(milliseconds=int(parts[0]), sequence=int(parts[1]))

    def __str__(self) -> str:
        return f"{self.milliseconds}-{self.sequence}"

    def is_after(self, other: RedisStreamId) -> bool:
        """Compare Redis IDs numerically rather than lexicographically."""
        return (self.milliseconds, self.sequence) > (other.milliseconds, other.sequence)


ZERO_STREAM_ID = RedisStreamId(milliseconds=0, sequence=0)


class RedisStreamEntry(BaseModel):
    """Validated immutable Redis event entry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: RedisStreamId
    event: str
    data: str


class CorruptStreamEventError(RuntimeError):
    """A Redis entry does not satisfy the frozen public event contract."""


def _event_fields(event: OutboundStreamEvent) -> tuple[str, str]:
    value = event.root
    if value.kind == "chat_completion":
        return "", value.data.model_dump_json()
    if value.kind == "agent_event":
        return value.data.type.value, value.data.model_dump_json()
    return "", value.data


def _validate_entry(event: str, data: str) -> None:
    try:
        if event:
            envelope = AgentEventEnvelope.model_validate_json(data)
            if envelope.type.value != event:
                raise CorruptStreamEventError("event name does not match its envelope")
        elif data != "[DONE]":
            OpenAIChatCompletionChunk.model_validate_json(data)
    except ValidationError as exc:
        raise CorruptStreamEventError("stream entry violates the SSE schema") from exc


def serialize_sse_event(entry: RedisStreamEntry) -> str:
    """Serialize one validated business entry using EventSource wire syntax."""
    _validate_entry(entry.event, entry.data)
    event_line = f"event: {entry.event}\n" if entry.event else ""
    data_lines = "".join(f"data: {line}\n" for line in entry.data.splitlines() or [""])
    return f"id: {entry.id}\n{event_line}{data_lines}\n"


def select_stream_cursor(
    after: str | None,
    last_event_id: str | None,
) -> RedisStreamId:
    """Select the newer valid cursor from query and EventSource header inputs."""
    candidates = [
        RedisStreamId.parse(value)
        for value in (after, last_event_id)
        if value is not None and value != ""
    ]
    if not candidates:
        return ZERO_STREAM_ID
    return max(candidates, key=lambda item: (item.milliseconds, item.sequence))


class RedisAgentEventSink(BaseAgentEventSink):
    """Turn-scoped writer and the sole production Redis XADD adapter."""

    def __init__(
        self,
        redis: Redis,
        *,
        conversation_id: int,
        turn_id: int,
        event_ttl_seconds: int,
        stream_maxlen: int,
    ) -> None:
        if conversation_id <= 0:
            raise ValueError("conversation_id must be positive")
        if turn_id <= 0:
            raise ValueError("turn_id must be positive")
        if event_ttl_seconds <= 0:
            raise ValueError("event_ttl_seconds must be positive")
        if stream_maxlen <= 0:
            raise ValueError("stream_maxlen must be positive")
        self._redis = redis
        self._conversation_id = conversation_id
        self._turn_id = turn_id
        self._key = _stream_key(conversation_id, turn_id)
        self._event_ttl_seconds = event_ttl_seconds
        self._stream_maxlen = stream_maxlen

    async def append(self, event: OutboundStreamEvent) -> str:
        """Append one event and refresh its bounded temporary retention."""
        value = event.root
        if value.kind == "agent_event":
            if int(value.data.conversation_id) != self._conversation_id:
                raise ValueError("event conversation_id does not match the scoped sink")
            if int(value.data.turn_id) != self._turn_id:
                raise ValueError("event turn_id does not match the scoped sink")
        event_name, data = _event_fields(event)
        stream_id = cast(
            str,
            await self._redis.xadd(
                self._key,
                {"event": event_name, "data": data},
                maxlen=self._stream_maxlen,
                approximate=True,
            ),
        )
        await self._redis.expire(self._key, self._event_ttl_seconds)
        return str(RedisStreamId.parse(stream_id))


class ConversationEventStore:
    """Concrete Redis reader and maintenance boundary for one conversation turn."""

    def __init__(
        self,
        redis: Redis,
        *,
        conversation_id: int,
        turn_id: int,
        event_ttl_seconds: int,
    ) -> None:
        if conversation_id <= 0:
            raise ValueError("conversation_id must be positive")
        if turn_id <= 0:
            raise ValueError("turn_id must be positive")
        if event_ttl_seconds <= 0:
            raise ValueError("event_ttl_seconds must be positive")
        self._redis = redis
        self._key = _stream_key(conversation_id, turn_id)
        self._event_ttl_seconds = event_ttl_seconds

    async def read_after(
        self,
        cursor: RedisStreamId,
        *,
        block_milliseconds: int,
        count: int = 100,
    ) -> tuple[RedisStreamEntry, ...]:
        """Block briefly and return entries strictly newer than the cursor."""
        raw = cast(
            list[tuple[str, list[tuple[str, dict[str, str]]]]],
            await self._redis.xread(
                {self._key: str(cursor)},
                count=count,
                block=block_milliseconds,
            ),
        )
        entries: list[RedisStreamEntry] = []
        for _, messages in raw:
            for stream_id, fields in messages:
                event = fields.get("event")
                data = fields.get("data")
                if event is None or data is None:
                    raise CorruptStreamEventError("stream entry lacks event or data")
                _validate_entry(event, data)
                entries.append(
                    RedisStreamEntry(
                        id=RedisStreamId.parse(stream_id),
                        event=event,
                        data=data,
                    )
                )
        return tuple(entries)

    async def refresh_ttl(self) -> None:
        """Refresh retention without creating a missing stream."""
        await self._redis.expire(self._key, self._event_ttl_seconds)

    async def exists(self) -> bool:
        """Return whether the turn stream currently exists."""
        return bool(await self._redis.exists(self._key))

    async def first_id(self) -> RedisStreamId | None:
        """Return the earliest retained event ID."""
        raw = cast(
            list[tuple[str, dict[str, str]]],
            await self._redis.xrange(self._key, min="-", max="+", count=1),
        )
        if not raw:
            return None
        return RedisStreamId.parse(raw[0][0])

    async def last_entries(self, *, count: int = 2) -> tuple[RedisStreamEntry, ...]:
        """Return the newest validated entries in chronological order."""
        if count <= 0:
            raise ValueError("count must be positive")
        raw = cast(
            list[tuple[str, dict[str, str]]],
            await self._redis.xrevrange(self._key, max="+", min="-", count=count),
        )
        entries: list[RedisStreamEntry] = []
        for stream_id, fields in reversed(raw):
            event = fields.get("event")
            data = fields.get("data")
            if event is None or data is None:
                raise CorruptStreamEventError("stream entry lacks event or data")
            _validate_entry(event, data)
            entries.append(
                RedisStreamEntry(
                    id=RedisStreamId.parse(stream_id),
                    event=event,
                    data=data,
                )
            )
        return tuple(entries)


class ConversationStreamingService:
    """Authorize and replay one conversation's temporary event stream."""

    def __init__(
        self,
        redis: Redis,
        access: BaseConversationStreamAccess,
        *,
        heartbeat_seconds: float,
        event_ttl_seconds: int,
        cold_start_max_heartbeats: int = 4,
    ) -> None:
        if heartbeat_seconds <= 0:
            raise ValueError("heartbeat_seconds must be positive")
        if event_ttl_seconds <= 0:
            raise ValueError("event_ttl_seconds must be positive")
        if cold_start_max_heartbeats < 1:
            raise ValueError("cold_start_max_heartbeats must be at least 1")
        self._redis = redis
        self._access = access
        self._heartbeat_seconds = heartbeat_seconds
        self._event_ttl_seconds = event_ttl_seconds
        self._cold_start_max_heartbeats = cold_start_max_heartbeats

    async def get_state(
        self,
        *,
        user_id: int,
        conversation_id: int,
    ) -> ConversationStreamState | None:
        """Authorize before any Redis operation."""
        return await self._access.get_stream_state(user_id, conversation_id)

    def stream(
        self,
        *,
        state: ConversationStreamState,
        cursor: RedisStreamId,
        passive_session_is_valid: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[str]:
        """Create a replay iterator after ownership has already been established."""
        return self._stream(
            state=state,
            cursor=cursor,
            passive_session_is_valid=passive_session_is_valid,
        )

    async def _stream(
        self,
        *,
        state: ConversationStreamState,
        cursor: RedisStreamId,
        passive_session_is_valid: Callable[[], Awaitable[bool]] | None,
    ) -> AsyncIterator[str]:
        if state.turn_id is None:
            return
        target_turn_id = state.turn_id
        store = ConversationEventStore(
            self._redis,
            conversation_id=state.conversation_id,
            turn_id=target_turn_id,
            event_ttl_seconds=self._event_ttl_seconds,
        )
        first_id = await store.first_id()
        awaiting_first_event = False
        cold_start_heartbeats = 0
        if first_id is None:
            if state.agent_status is AgentStatus.RUNNING and cursor == ZERO_STREAM_ID:
                awaiting_first_event = True
            else:
                reason = (
                    StreamResetReason.STREAM_MISSING
                    if state.agent_status is AgentStatus.RUNNING
                    else StreamResetReason.TERMINAL_STREAM_MISSING
                )
                reset = self._reset_entry(state, reason)
                if reset is not None:
                    yield serialize_sse_event(reset)
                return
        elif cursor != ZERO_STREAM_ID and first_id.is_after(cursor):
            reset = self._reset_entry(state, StreamResetReason.CURSOR_EXPIRED)
            if reset is not None:
                yield serialize_sse_event(reset)
            return

        block_milliseconds = max(1, int(self._heartbeat_seconds * 800))
        drain_poll_milliseconds = min(block_milliseconds, 25)
        current = cursor
        pending_done: RedisStreamEntry | None = None
        next_ping_at = time.monotonic() + self._heartbeat_seconds
        while True:
            try:
                entries = await store.read_after(
                    current,
                    block_milliseconds=(
                        drain_poll_milliseconds
                        if pending_done is not None
                        else block_milliseconds
                    ),
                )
            except CorruptStreamEventError:
                reset = self._reset_entry(state, StreamResetReason.CORRUPT_EVENT)
                if reset is not None:
                    yield serialize_sse_event(reset)
                return
            if passive_session_is_valid is not None and not await passive_session_is_valid():
                return
            if entries:
                awaiting_first_event = False
                cold_start_heartbeats = 0
                next_ping_at = time.monotonic() + self._heartbeat_seconds
                saw_done = False
                for entry in entries:
                    current = entry.id
                    if entry.data == "[DONE]":
                        pending_done = entry
                        saw_done = True
                    else:
                        yield serialize_sse_event(entry)
                if not saw_done:
                    continue

            latest = await self._access.get_stream_state(state.user_id, state.conversation_id)
            if latest is None:
                return
            if latest.turn_id != target_turn_id:
                try:
                    terminal_entries = await store.last_entries()
                except CorruptStreamEventError:
                    reset = self._reset_entry(state, StreamResetReason.CORRUPT_EVENT)
                    if reset is not None:
                        yield serialize_sse_event(reset)
                    return
                if self._has_legal_terminal(
                    terminal_entries,
                    agent_status=AgentStatus.IDLE,
                ):
                    if (
                        pending_done is not None
                        and terminal_entries
                        and pending_done.id == terminal_entries[-1].id
                    ):
                        yield serialize_sse_event(pending_done)
                    return
                if self._has_legal_terminal(
                    terminal_entries,
                    agent_status=AgentStatus.FAILED,
                ):
                    return
                reset = self._reset_entry(
                    state,
                    StreamResetReason.TERMINAL_STREAM_MISSING,
                )
                if reset is not None:
                    yield serialize_sse_event(reset)
                return
            if latest.agent_status is not AgentStatus.RUNNING:
                try:
                    terminal_entries = await store.last_entries()
                except CorruptStreamEventError:
                    reset = self._reset_entry(latest, StreamResetReason.CORRUPT_EVENT)
                    if reset is not None:
                        yield serialize_sse_event(reset)
                    return
                if self._has_legal_terminal(
                    terminal_entries,
                    agent_status=latest.agent_status,
                ):
                    if (
                        pending_done is not None
                        and terminal_entries
                        and pending_done.id == terminal_entries[-1].id
                    ):
                        yield serialize_sse_event(pending_done)
                    return
                reset = self._reset_entry(
                    latest,
                    StreamResetReason.TERMINAL_STREAM_MISSING,
                )
                if reset is not None:
                    yield serialize_sse_event(reset)
                return
            if awaiting_first_event:
                if await store.exists():
                    awaiting_first_event = False
                    cold_start_heartbeats = 0
                else:
                    cold_start_heartbeats += 1
                    if cold_start_heartbeats > self._cold_start_max_heartbeats:
                        reset = self._reset_entry(latest, StreamResetReason.STREAM_MISSING)
                        if reset is not None:
                            yield serialize_sse_event(reset)
                        return
            elif not await store.exists():
                reset = self._reset_entry(latest, StreamResetReason.STREAM_MISSING)
                if reset is not None:
                    yield serialize_sse_event(reset)
                return
            state = latest
            now = time.monotonic()
            if pending_done is None or now >= next_ping_at:
                next_ping_at = now + self._heartbeat_seconds
                yield ": ping\n\n"

    @staticmethod
    def _has_legal_terminal(
        entries: tuple[RedisStreamEntry, ...],
        *,
        agent_status: AgentStatus,
    ) -> bool:
        if not entries:
            return False
        last = entries[-1]
        if agent_status is AgentStatus.FAILED:
            return last.event == AgentEventType.LOOP_FAILED.value
        return (
            agent_status is AgentStatus.IDLE
            and len(entries) == 2
            and entries[0].event == AgentEventType.LOOP_COMPLETED.value
            and last.event == ""
            and last.data == "[DONE]"
        )

    @staticmethod
    def _reset_entry(
        state: ConversationStreamState,
        reason: StreamResetReason,
    ) -> RedisStreamEntry | None:
        if state.request_message_id is None or state.turn_id is None:
            return None
        envelope = AgentEventEnvelope(
            conversation_id=str(state.conversation_id),
            request_message_id=str(state.request_message_id),
            turn_id=str(state.turn_id),
            type=AgentEventType.STREAM_RESET,
            created_at=datetime.now(UTC),
            data=StreamResetData(reason=reason),
        )
        return RedisStreamEntry(
            id=ZERO_STREAM_ID,
            event=AgentEventType.STREAM_RESET.value,
            data=envelope.model_dump_json(),
        )


def _stream_key(conversation_id: int, turn_id: int) -> str:
    if conversation_id <= 0:
        raise ValueError("conversation_id must be positive")
    if turn_id <= 0:
        raise ValueError("turn_id must be positive")
    return f"conversation:{conversation_id}:turn:{turn_id}:events"
