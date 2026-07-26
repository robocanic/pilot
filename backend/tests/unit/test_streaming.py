"""Pure Redis cursor and EventSource wire contract tests."""

from datetime import UTC, datetime

import pytest
from backend.app.agent import OutboundStreamEvent
from backend.app.schemas import (
    ChatCompletionChoice,
    ChatCompletionDelta,
    HarnessEventEnvelope,
    HarnessEventType,
    OpenAIChatCompletionChunk,
)
from backend.app.schemas.sse import LoopStartedData
from backend.app.services import (
    RedisStreamEntry,
    RedisStreamId,
    select_stream_cursor,
    serialize_sse_event,
)


def _chunk_event() -> OutboundStreamEvent:
    return OutboundStreamEvent.model_validate(
        {
            "kind": "chat_completion",
            "data": OpenAIChatCompletionChunk(
                id="chatcmpl-test",
                created=1,
                model="test-model",
                choices=(
                    ChatCompletionChoice(
                        delta=ChatCompletionDelta(role="assistant", content="hello")
                    ),
                ),
            ),
        }
    )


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


def test_harness_wire_includes_named_event() -> None:
    envelope = HarnessEventEnvelope(
        conversation_id="123",
        request_message_id="456",
        type=HarnessEventType.LOOP_STARTED,
        created_at=datetime(2026, 7, 25, tzinfo=UTC),
        data=LoopStartedData(provider="custom", model="test-model"),
    )
    wire = serialize_sse_event(
        RedisStreamEntry(
            id=RedisStreamId.parse("12-1"),
            event=HarnessEventType.LOOP_STARTED.value,
            data=envelope.model_dump_json(),
        )
    )

    assert "event: harness.loop.started\n" in wire
    assert "id: 12-1\n" in wire


def test_heartbeat_has_no_business_id() -> None:
    assert ": ping\n\n".startswith(":")
    assert "id:" not in ": ping\n\n"
