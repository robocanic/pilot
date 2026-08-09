"""Frozen data model, Base interface, and wire-contract tests."""

import inspect
from pathlib import Path

import pytest
from backend.app import agent
from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseAgentLoopLauncher,
    BaseChatModelAdapter,
    BaseCompletionIdFactory,
    BaseConversationStreamAccess,
    BaseMessagePersistence,
    BaseToolExecutor,
    BaseToolRegistry,
    MessageRole,
    OutboundStreamEvent,
    PersistedMessage,
)
from backend.app.schemas import (
    AgentEventEnvelope,
    DoneFrame,
    OpenAIChatCompletionChunk,
    StreamResetReason,
)
from backend.tests.agent.fixtures.contract_trace import (
    RecordingAgentEventSink,
    RecordingMessagePersistence,
    SequenceCompletionIdFactory,
)
from pydantic import TypeAdapter, ValidationError

CONTRACTS = Path("docs/contracts/phase1")


def test_agent_public_surface_uses_explicit_abstract_bases() -> None:
    bases = (
        BaseAgentEventSink,
        BaseAgentLoopLauncher,
        BaseChatModelAdapter,
        BaseCompletionIdFactory,
        BaseConversationStreamAccess,
        BaseMessagePersistence,
        BaseToolExecutor,
        BaseToolRegistry,
    )
    assert all(inspect.isabstract(base) for base in bases)
    assert all("Protocol" not in repr(base.__mro__) for base in bases)
    assert not hasattr(agent, "Protocol")


def test_agent_package_exports_frozen_contracts() -> None:
    expected = {
        "AgentExecutionContext",
        "BaseAgentEventSink",
        "BaseAgentLoopLauncher",
        "BaseChatModelAdapter",
        "BaseMessagePersistence",
        "PersistedMessage",
        "ToolInvocation",
    }
    assert expected <= set(agent.__all__)


def test_persisted_message_enforces_role_shape_and_is_immutable() -> None:
    message = PersistedMessage(
        id=1,
        user_id=1,
        conversation_id=1,
        sequence_no=1,
        role=MessageRole.USER,
        content="hello",
    )
    with pytest.raises(ValidationError):
        PersistedMessage(
            id=2,
            user_id=1,
            conversation_id=1,
            sequence_no=2,
            role=MessageRole.TOOL,
            content="result",
            request_message_id=1,
        )
    with pytest.raises(ValidationError):
        PersistedMessage.model_validate({**message.model_dump(), "unknown": True})


def load_json_fixture(name: str) -> dict[str, object]:
    value = TypeAdapter(dict[str, object]).validate_json(
        (CONTRACTS / name).read_text(encoding="utf-8")
    )
    return value


def test_sse_golden_fixtures_validate_and_hide_private_state() -> None:
    fixture = load_json_fixture("sse-golden.json")
    OpenAIChatCompletionChunk.model_validate(fixture["text_chunk"])
    OpenAIChatCompletionChunk.model_validate(fixture["tool_chunk"])
    AgentEventEnvelope.model_validate(fixture["assistant_persisted"])
    AgentEventEnvelope.model_validate(fixture["tool_persisted"])
    reset = AgentEventEnvelope.model_validate(fixture["stream_reset"])
    assert reset.data.reason is StreamResetReason.CURSOR_EXPIRED
    DoneFrame.model_validate(fixture["done"])
    serialized = (CONTRACTS / "sse-golden.json").read_text(encoding="utf-8")
    assert "provider_state" not in serialized
    assert '"metadata"' not in serialized


def test_http_golden_freezes_idempotency_pagination_and_public_ids() -> None:
    fixture = load_json_fixture("http-golden.json")
    replay = fixture["idempotent_replay"]
    pagination = fixture["pagination"]
    assert isinstance(replay, dict)
    assert replay == {"status_code": 202, "resets_stream": False, "starts_agent": False}
    assert isinstance(pagination, dict)
    assert pagination["default_page_size"] == 20
    assert pagination["maximum_page_size"] == 100
    serialized = (CONTRACTS / "http-golden.json").read_text(encoding="utf-8")
    assert "provider_state" not in serialized
    assert '"metadata"' not in serialized


def test_reset_reason_is_closed_stable_enum() -> None:
    assert {reason.value for reason in StreamResetReason} == {
        "cursor_expired",
        "stream_missing",
        "terminal_stream_missing",
        "corrupt_event",
    }


@pytest.mark.asyncio
async def test_recording_fakes_are_explicit_base_implementations() -> None:
    response = PersistedMessage(
        id=2,
        user_id=1,
        conversation_id=1,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="done",
        request_message_id=1,
    )
    context = AgentExecutionContext(
        user_id=1,
        conversation_id=1,
        request_message_id=1,
    )
    persistence = RecordingMessagePersistence([], response)
    assert await persistence.load_context(context) == ()
    assert persistence.calls == ["load:1"]

    sink = RecordingAgentEventSink()
    event = OutboundStreamEvent.model_validate(
        {
            "kind": "done",
            "data": "[DONE]",
        }
    )
    assert await sink.append(event) == "1-0"
    assert sink.events == [event]

    failing_sink = RecordingAgentEventSink(fail_on_append=True)
    with pytest.raises(ConnectionError, match="scripted EventSink failure"):
        await failing_sink.append(event)

    completion_ids = SequenceCompletionIdFactory(["chatcmpl_agent_01"])
    assert completion_ids.create() == "chatcmpl_agent_01"
