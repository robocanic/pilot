"""Redis Stream persistence and resumable SSE delivery."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import cast

from backend.app.agent import (
    BaseAgentEventSink,
    BaseConversationStreamAccess,
    OutboundStreamEvent,
    TurnStatus,
    TurnStreamState,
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
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

_LOGGER = logging.getLogger(__name__)
_DEFAULT_REDIS_OP_TIMEOUT_SECONDS = 5.0
_MAX_DRAIN_POLL_MS = 200
_MAX_FAILURE_TERMINAL_WAIT_MS = 150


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


def _parse_stream_entry(stream_id: str, fields: dict[str, str]) -> RedisStreamEntry:
    event = fields.get("event")
    data = fields.get("data")
    if event is None or data is None:
        raise CorruptStreamEventError("stream entry lacks event or data")
    _validate_entry(event, data)
    return RedisStreamEntry(
        id=RedisStreamId.parse(stream_id),
        event=event,
        data=data,
    )


def _format_sse_event(entry: RedisStreamEntry) -> str:
    """Format an already-validated entry using EventSource wire syntax."""
    event_line = f"event: {entry.event}\n" if entry.event else ""
    data_lines = "".join(f"data: {line}\n" for line in entry.data.splitlines() or [""])
    return f"id: {entry.id}\n{event_line}{data_lines}\n"


def serialize_sse_event(entry: RedisStreamEntry) -> str:
    """Validate and serialize one business entry using EventSource wire syntax."""
    _validate_entry(entry.event, entry.data)
    return _format_sse_event(entry)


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
        operation_timeout_seconds: float = _DEFAULT_REDIS_OP_TIMEOUT_SECONDS,
    ) -> None:
        self._key = _stream_key(conversation_id, turn_id)
        if event_ttl_seconds <= 0:
            raise ValueError("event_ttl_seconds must be positive")
        if stream_maxlen <= 0:
            raise ValueError("stream_maxlen must be positive")
        if operation_timeout_seconds <= 0:
            raise ValueError("operation_timeout_seconds must be positive")
        self._redis = redis
        self._conversation_id = conversation_id
        self._turn_id = turn_id
        self._event_ttl_seconds = event_ttl_seconds
        self._stream_maxlen = stream_maxlen
        self._operation_timeout_seconds = operation_timeout_seconds

    async def append(self, event: OutboundStreamEvent) -> str:
        """Append one event and refresh its bounded temporary retention in 1 RTT."""
        value = event.root
        if value.kind == "agent_event":
            if int(value.data.conversation_id) != self._conversation_id:
                raise ValueError("event conversation_id does not match the scoped sink")
            if int(value.data.turn_id) != self._turn_id:
                raise ValueError("event turn_id does not match the scoped sink")
        event_name, data = _event_fields(event)
        async with asyncio.timeout(self._operation_timeout_seconds):
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.xadd(
                    self._key,
                    {"event": event_name, "data": data},
                    maxlen=self._stream_maxlen,
                    approximate=True,
                )
                pipe.expire(self._key, self._event_ttl_seconds)
                results = await pipe.execute()
        stream_id = cast(str, results[0])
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
        operation_timeout_seconds: float = _DEFAULT_REDIS_OP_TIMEOUT_SECONDS,
    ) -> None:
        self._key = _stream_key(conversation_id, turn_id)
        if event_ttl_seconds <= 0:
            raise ValueError("event_ttl_seconds must be positive")
        if operation_timeout_seconds <= 0:
            raise ValueError("operation_timeout_seconds must be positive")
        self._redis = redis
        self._event_ttl_seconds = event_ttl_seconds
        self._operation_timeout_seconds = operation_timeout_seconds

    async def read_after(
        self,
        cursor: RedisStreamId,
        *,
        block_milliseconds: int,
        count: int = 100,
    ) -> tuple[RedisStreamEntry, ...]:
        """Read entries strictly newer than cursor; block_milliseconds=0 performs a non-blocking read."""
        timeout_seconds = self._operation_timeout_seconds + (max(0, block_milliseconds) / 1000.0)
        async with asyncio.timeout(timeout_seconds):
            raw = cast(
                list[tuple[str, list[tuple[str, dict[str, str]]]]],
                await self._redis.xread(
                    {self._key: str(cursor)},
                    count=count,
                    block=block_milliseconds if block_milliseconds > 0 else None,
                ),
            )
        entries: list[RedisStreamEntry] = []
        for _, messages in raw:
            for stream_id, fields in messages:
                entries.append(_parse_stream_entry(stream_id, fields))
        return tuple(entries)

    async def refresh_ttl(self) -> None:
        """Refresh retention without creating a missing stream."""
        async with asyncio.timeout(self._operation_timeout_seconds):
            await self._redis.expire(self._key, self._event_ttl_seconds)

    async def refresh_ttl_if_exists(self) -> bool:
        """Atomically verify the turn stream exists and extend its TTL in 1 RTT."""
        async with asyncio.timeout(self._operation_timeout_seconds):
            return bool(await self._redis.expire(self._key, self._event_ttl_seconds))

    async def exists(self) -> bool:
        """Return whether the turn stream currently exists."""
        async with asyncio.timeout(self._operation_timeout_seconds):
            return bool(await self._redis.exists(self._key))

    async def first_id(self) -> RedisStreamId | None:
        """Return the earliest retained event ID."""
        async with asyncio.timeout(self._operation_timeout_seconds):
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
        async with asyncio.timeout(self._operation_timeout_seconds):
            raw = cast(
                list[tuple[str, dict[str, str]]],
                await self._redis.xrevrange(self._key, max="+", min="-", count=count),
            )
        return tuple(_parse_stream_entry(stream_id, fields) for stream_id, fields in reversed(raw))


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
        operation_timeout_seconds: float = _DEFAULT_REDIS_OP_TIMEOUT_SECONDS,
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
        self._operation_timeout_seconds = operation_timeout_seconds

    async def get_state(
        self,
        *,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        """Authorize a fixed Turn stream before any Redis operation."""
        return await self._access.get_turn_stream_state(
            user_id,
            conversation_id,
            turn_id,
        )

    def stream(
        self,
        *,
        state: TurnStreamState,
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
        state: TurnStreamState,
        cursor: RedisStreamId,
        passive_session_is_valid: Callable[[], Awaitable[bool]] | None,
    ) -> AsyncIterator[str]:
        store = ConversationEventStore(
            self._redis,
            conversation_id=state.conversation_id,
            turn_id=state.turn_id,
            event_ttl_seconds=self._event_ttl_seconds,
            operation_timeout_seconds=self._operation_timeout_seconds,
        )
        try:
            first_id = await store.first_id()
        except (RedisError, TimeoutError) as exc:
            _LOGGER.warning(
                "SSE initial Redis read failed (conversation_id=%s, turn_id=%s, exception_type=%s)",
                state.conversation_id,
                state.turn_id,
                type(exc).__name__,
            )
            return

        awaiting_first_event = False
        cold_start_heartbeats = 0
        if first_id is None:
            if state.turn_status is TurnStatus.RUNNING and cursor == ZERO_STREAM_ID:
                awaiting_first_event = True
            else:
                reason = (
                    StreamResetReason.STREAM_MISSING
                    if state.turn_status is TurnStatus.RUNNING
                    else StreamResetReason.TERMINAL_STREAM_MISSING
                )
                yield _format_sse_event(self._reset_entry(state, reason))
                return
        elif cursor != ZERO_STREAM_ID and first_id.is_after(cursor):
            yield _format_sse_event(
                self._reset_entry(state, StreamResetReason.CURSOR_EXPIRED)
            )
            return

        block_milliseconds = max(1, int(self._heartbeat_seconds * 800))
        drain_poll_milliseconds = min(block_milliseconds, 25)
        current_drain_poll_ms = drain_poll_milliseconds
        current = cursor
        pending_done: RedisStreamEntry | None = None
        next_ping_at = time.monotonic() + self._heartbeat_seconds
        next_session_check_at = 0.0

        try:
            while True:
                try:
                    entries = await store.read_after(
                        current,
                        block_milliseconds=(
                            current_drain_poll_ms
                            if pending_done is not None
                            else block_milliseconds
                        ),
                    )
                except CorruptStreamEventError:
                    yield _format_sse_event(
                        self._reset_entry(state, StreamResetReason.CORRUPT_EVENT)
                    )
                    return

                now = time.monotonic()
                if passive_session_is_valid is not None and (
                    not entries or now >= next_session_check_at
                ):
                    if not await passive_session_is_valid():
                        return
                    next_session_check_at = now + self._heartbeat_seconds

                saw_terminal = False
                if entries:
                    awaiting_first_event = False
                    cold_start_heartbeats = 0
                    next_ping_at = now + self._heartbeat_seconds
                    for entry in entries:
                        current = entry.id
                        if entry.data == "[DONE]":
                            pending_done = entry
                            saw_terminal = True
                        else:
                            yield _format_sse_event(entry)
                            if entry.event == AgentEventType.LOOP_FAILED.value:
                                saw_terminal = True
                    if not saw_terminal:
                        continue

                latest = await self._access.get_turn_stream_state(
                    state.user_id,
                    state.conversation_id,
                    state.turn_id,
                )
                if latest is None:
                    return
                if latest.turn_status is not TurnStatus.RUNNING:
                    # Drain any trailing entries appended after our last read_after before closing.
                    try:
                        if not saw_terminal and pending_done is None:
                            while True:
                                trailing = await store.read_after(
                                    current,
                                    block_milliseconds=0,
                                )
                                if not trailing:
                                    break
                                for entry in trailing:
                                    current = entry.id
                                    if entry.data == "[DONE]":
                                        pending_done = entry
                                    else:
                                        yield _format_sse_event(entry)
                        terminal_entries = await store.last_entries()
                    except CorruptStreamEventError:
                        yield _format_sse_event(
                            self._reset_entry(latest, StreamResetReason.CORRUPT_EVENT)
                        )
                        return

                    if (
                        latest.turn_status is TurnStatus.FAILED
                        and not self._has_legal_terminal(
                            terminal_entries,
                            turn_status=latest.turn_status,
                        )
                    ):
                        # Failure path commits DB before writing loop.failed; allow a brief drain.
                        try:
                            late_entries = await store.read_after(
                                current,
                                block_milliseconds=min(
                                    block_milliseconds,
                                    _MAX_FAILURE_TERMINAL_WAIT_MS,
                                ),
                            )
                            for entry in late_entries:
                                current = entry.id
                                if entry.data == "[DONE]":
                                    pending_done = entry
                                else:
                                    yield _format_sse_event(entry)
                            if late_entries:
                                terminal_entries = await store.last_entries()
                        except CorruptStreamEventError:
                            yield _format_sse_event(
                                self._reset_entry(latest, StreamResetReason.CORRUPT_EVENT)
                            )
                            return

                    if self._has_legal_terminal(
                        terminal_entries,
                        turn_status=latest.turn_status,
                    ):
                        if (
                            pending_done is not None
                            and terminal_entries
                            and pending_done.id == terminal_entries[-1].id
                        ):
                            yield _format_sse_event(pending_done)
                        return
                    yield _format_sse_event(
                        self._reset_entry(latest, StreamResetReason.TERMINAL_STREAM_MISSING)
                    )
                    return

                if awaiting_first_event:
                    if await store.refresh_ttl_if_exists():
                        awaiting_first_event = False
                        cold_start_heartbeats = 0
                    else:
                        cold_start_heartbeats += 1
                        if cold_start_heartbeats > self._cold_start_max_heartbeats:
                            yield _format_sse_event(
                                self._reset_entry(latest, StreamResetReason.STREAM_MISSING)
                            )
                            return
                elif not await store.refresh_ttl_if_exists():
                    yield _format_sse_event(
                        self._reset_entry(latest, StreamResetReason.STREAM_MISSING)
                    )
                    return

                state = latest
                if pending_done is not None and not entries:
                    current_drain_poll_ms = min(
                        current_drain_poll_ms * 2,
                        min(block_milliseconds, _MAX_DRAIN_POLL_MS),
                    )
                now = time.monotonic()
                if pending_done is None or now >= next_ping_at:
                    next_ping_at = now + self._heartbeat_seconds
                    yield ": ping\n\n"
        except (RedisError, TimeoutError, SQLAlchemyError) as exc:
            _LOGGER.warning(
                "SSE stream terminated due to dependency error "
                "(conversation_id=%s, turn_id=%s, exception_type=%s)",
                state.conversation_id,
                state.turn_id,
                type(exc).__name__,
            )
            return

    @staticmethod
    def _has_legal_terminal(
        entries: tuple[RedisStreamEntry, ...],
        *,
        turn_status: TurnStatus,
    ) -> bool:
        if not entries:
            return False
        last = entries[-1]
        if turn_status is TurnStatus.FAILED:
            return last.event == AgentEventType.LOOP_FAILED.value
        return (
            turn_status is TurnStatus.COMPLETED
            and len(entries) == 2
            and entries[0].event == AgentEventType.LOOP_COMPLETED.value
            and last.event == ""
            and last.data == "[DONE]"
        )

    @staticmethod
    def _reset_entry(
        state: TurnStreamState,
        reason: StreamResetReason,
    ) -> RedisStreamEntry:
        envelope = AgentEventEnvelope(
            conversation_id=str(state.conversation_id),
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
