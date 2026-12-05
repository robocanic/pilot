"""Frozen data model, Base interface, and wire-contract tests."""

import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest
from backend.app import agent
from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseAgentEventSinkFactory,
    BaseAgentLoopLauncher,
    BaseChatModelAdapter,
    BaseCompletionIdFactory,
    BaseConversationStreamAccess,
    BaseMessagePersistence,
    BaseToolExecutor,
    BaseToolRegistry,
    CompatibilityProfile,
    InternalMessagePersisted,
    MessageRole,
    OutboundStreamEvent,
    PersistedMessage,
    ProviderConfig,
    ProviderName,
    TurnStatus,
    TurnStreamState,
    TurnTerminalSummary,
    TurnUsage,
)
from backend.app.schemas import (
    AgentEventEnvelope,
    DoneFrame,
    OpenAIChatCompletionChunk,
    StreamResetReason,
)
from backend.tests.agent.fixtures.contract_trace import (
    RecordingAgentEventSink,
    RecordingAgentEventSinkFactory,
    RecordingMessagePersistence,
    SequenceCompletionIdFactory,
)
from backend.tests.fakes.llm import (
    ScriptedInvalidToolCall,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
)
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.messages.utils import message_chunk_to_message
from pydantic import TypeAdapter, ValidationError

CONTRACTS = Path("docs/contracts/phase1")


def test_agent_public_surface_uses_explicit_abstract_bases() -> None:
    bases = (
        BaseAgentEventSink,
        BaseAgentEventSinkFactory,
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
        "BaseAgentEventSinkFactory",
        "BaseAgentLoopLauncher",
        "BaseChatModelAdapter",
        "BaseMessagePersistence",
        "PersistedMessage",
        "ToolInvocation",
        "TurnStatus",
        "TurnStreamState",
        "TurnTerminalSummary",
        "TurnUsage",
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
        turn_id=10,
    )
    context = AgentExecutionContext(
        user_id=1,
        conversation_id=1,
        request_message_id=1,
        turn_id=10,
    )
    persistence = RecordingMessagePersistence([], response)
    assert await persistence.load_context(context) == ()
    step_usage = TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    persisted, cumulative = await persistence.persist_assistant(
        context,
        AIMessage(content="done", id="ai_1"),
        "chatcmpl_agent_01",
        step_usage=step_usage,
    )
    assert persisted == response
    assert cumulative == step_usage
    completed = await persistence.complete_turn(context, final_message_id=2)
    assert completed.turn_status is TurnStatus.COMPLETED
    assert completed.final_message_id == 2
    assert completed.usage == step_usage
    assert completed.model_calls == 1
    failed = await persistence.fail_and_repair(context, "err", "failed")
    assert failed is not None
    assert failed.turn_status is TurnStatus.FAILED
    assert failed.error_code == "err"
    assert failed.usage == step_usage
    assert persistence.calls == [
        "load:1:10",
        "assistant:1:10:ai_1:chatcmpl_agent_01",
        "complete:1:10:2",
        "fail:1:10:err:failed",
    ]

    sink_factory = RecordingAgentEventSinkFactory()
    sink = sink_factory.for_context(context)
    event = OutboundStreamEvent.model_validate(
        {
            "kind": "done",
            "data": "[DONE]",
        }
    )
    assert await sink.append(event) == "1-0"
    assert sink_factory.sinks_by_turn[10].events == [event]

    failing_sink = RecordingAgentEventSink(fail_on_append=True)
    with pytest.raises(ConnectionError, match="scripted EventSink failure"):
        await failing_sink.append(event)

    completion_ids = SequenceCompletionIdFactory(["chatcmpl_agent_01"])
    assert completion_ids.create() == "chatcmpl_agent_01"


def test_agent_domain_models_expose_turn_stream_and_usage_fields() -> None:
    config = ProviderConfig.model_validate(
        {
            "provider": ProviderName.OPENAI_CHAT_COMPLETIONS,
            "compatibility_profile": CompatibilityProfile.OPENAI,
            "model": "gpt-4o-mini",
            "base_url": "https://example.invalid/v1",
            "api_key": "fake-key",
            "request_timeout_seconds": 10,
            "max_retries": 0,
        }
    )
    assert config.stream_usage is False

    stream_state = TurnStreamState(
        user_id=1,
        conversation_id=2,
        turn_id=4,
        turn_status=TurnStatus.RUNNING,
    )
    assert stream_state.turn_id == 4
    assert stream_state.turn_status is TurnStatus.RUNNING

    finished_at = datetime(2026, 7, 25, 12, 0, 3, tzinfo=UTC)
    summary = TurnTerminalSummary(
        turn_status=TurnStatus.COMPLETED,
        final_message_id=9,
        model_calls=2,
        tool_calls=1,
        usage=TurnUsage(input_tokens=12, output_tokens=8, total_tokens=20),
        first_token_at=None,
        finished_at=finished_at,
    )
    assert summary.final_message_id == 9
    with pytest.raises(ValidationError):
        TurnTerminalSummary(
            turn_status=TurnStatus.RUNNING,
            final_message_id=None,
            model_calls=0,
            tool_calls=0,
            finished_at=finished_at,
        )
    with pytest.raises(ValidationError):
        TurnTerminalSummary(
            turn_status=TurnStatus.FAILED,
            final_message_id=None,
            model_calls=0,
            tool_calls=0,
            finished_at=finished_at,
        )

    assistant = PersistedMessage(
        id=2,
        user_id=1,
        conversation_id=2,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="ok",
        request_message_id=1,
        turn_id=4,
        created_at=finished_at,
    )
    assert assistant.created_at == finished_at
    usage = TurnUsage(input_tokens=12, output_tokens=8, total_tokens=20)
    persisted_event = InternalMessagePersisted(
        message=assistant,
        completion_id="chatcmpl_1",
        usage=usage,
    )
    assert persisted_event.usage == usage


@pytest.mark.asyncio
async def test_scripted_llm_supports_invalid_tool_calls_last_chunk_and_usage_only_chunk() -> None:
    model = ScriptedStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="ai_mixed",
                content="Let me check...",
                calls=(
                    ScriptedToolCall(
                        id="call_valid",
                        name="lookup",
                        argument_fragments=('{"city":"HZ"}',),
                    ),
                ),
                invalid_calls=(
                    ScriptedInvalidToolCall(
                        id="call_bad",
                        name="lookup",
                        argument_fragments=("{bad", "}"),
                        error="malformed json",
                    ),
                ),
                usage=ScriptedUsage(input_tokens=10, output_tokens=4),
                emit_usage_only_chunk=True,
                mark_last_chunk=True,
            ),
            ScriptedTextResponse(
                message_id="ai_final",
                chunks=("hello ", "tail"),
                usage=ScriptedUsage(input_tokens=20, output_tokens=6),
                emit_usage_only_chunk=True,
                mark_last_chunk=True,
            ),
        )
    )

    first_chunks = [
        chunk async for chunk in model.astream([HumanMessage(content="run")])
    ]
    assert all(isinstance(chunk, AIMessageChunk) for chunk in first_chunks)
    last_tool_payload = next(
        chunk for chunk in first_chunks if chunk.response_metadata.get("finish_reason") == "tool_calls"
    )
    assert last_tool_payload.chunk_position == "last"
    assert last_tool_payload.usage_metadata is None
    usage_only_chunks = [
        chunk
        for chunk in first_chunks
        if chunk.content == "" and not chunk.tool_call_chunks and chunk.usage_metadata is not None
    ]
    assert len(usage_only_chunks) == 1
    assert usage_only_chunks[0].usage_metadata == {
        "input_tokens": 10,
        "output_tokens": 4,
        "total_tokens": 14,
    }
    merged_first = first_chunks[0]
    for chunk in first_chunks[1:]:
        merged_first += chunk
    first_msg = message_chunk_to_message(merged_first)
    assert isinstance(first_msg, AIMessage)
    assert first_msg.content == "Let me check..."
    assert len(first_msg.tool_calls) == 1
    assert first_msg.tool_calls[0]["id"] == "call_valid"
    assert len(first_msg.invalid_tool_calls) == 1
    assert first_msg.invalid_tool_calls[0]["id"] == "call_bad"
    assert first_msg.invalid_tool_calls[0]["args"] == "{bad}"

    second_chunks = [
        chunk async for chunk in model.astream([HumanMessage(content="finish")])
    ]
    tail_chunk = next(chunk for chunk in second_chunks if chunk.content == "tail")
    assert tail_chunk.chunk_position == "last"
    assert tail_chunk.response_metadata == {"finish_reason": "stop"}
    assert tail_chunk.usage_metadata is None
    second_usage_chunks = [
        chunk
        for chunk in second_chunks
        if chunk.content == "" and chunk.usage_metadata is not None
    ]
    assert len(second_usage_chunks) == 1
    assert second_usage_chunks[0].usage_metadata == {
        "input_tokens": 20,
        "output_tokens": 6,
        "total_tokens": 26,
    }


def test_turn_usage_rejects_negative_counts_and_sums_cleanly() -> None:
    with pytest.raises(ValidationError):
        TurnUsage(input_tokens=-1, output_tokens=0, total_tokens=0)
    with pytest.raises(ValidationError):
        TurnUsage(input_tokens=0, output_tokens=-1, total_tokens=0)
    with pytest.raises(ValidationError):
        TurnUsage(input_tokens=0, output_tokens=0, total_tokens=-1)
    first = TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    second = TurnUsage(input_tokens=20, output_tokens=7, total_tokens=27)
    assert first.add(second) == TurnUsage(input_tokens=30, output_tokens=12, total_tokens=42)
    assert first.add(None) == first
    assert {status.value for status in TurnStatus} == {"running", "completed", "failed"}


def test_persisted_message_enforces_turn_id_by_role() -> None:
    with pytest.raises(ValidationError):
        PersistedMessage(
            id=1,
            user_id=1,
            conversation_id=1,
            sequence_no=1,
            role=MessageRole.USER,
            content="hi",
            turn_id=9,
        )
    with pytest.raises(ValidationError):
        PersistedMessage(
            id=2,
            user_id=1,
            conversation_id=1,
            sequence_no=2,
            role=MessageRole.ASSISTANT,
            content="ok",
            request_message_id=1,
            turn_id=None,
        )
    with pytest.raises(ValidationError):
        PersistedMessage(
            id=3,
            user_id=1,
            conversation_id=1,
            sequence_no=3,
            role=MessageRole.TOOL,
            content="result",
            tool_call_id="call_1",
            request_message_id=1,
            turn_id=None,
        )
    assistant = PersistedMessage(
        id=2,
        user_id=1,
        conversation_id=1,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="ok",
        request_message_id=1,
        turn_id=9,
    )
    assert assistant.turn_id == 9
    tool = PersistedMessage(
        id=3,
        user_id=1,
        conversation_id=1,
        sequence_no=3,
        role=MessageRole.TOOL,
        content="result",
        tool_call_id="call_1",
        request_message_id=1,
        turn_id=9,
    )
    assert tool.turn_id == 9


def test_f8_golden_fixtures_define_turn_first_contract() -> None:
    http_golden = load_json_fixture("http-golden.json")
    sse_golden = load_json_fixture("sse-golden.json")
    trace_golden = load_json_fixture("agent-trace-golden.json")

    conversation_detail = http_golden["conversation_detail"]
    assert isinstance(conversation_detail, dict)
    assert "events_url" not in conversation_detail
    assert "active_turn_id" in conversation_detail

    turn_accepted = http_golden["turn_accepted"]
    assert isinstance(turn_accepted, dict)
    assert set(turn_accepted.keys()) == {"conversation", "turn"}
    accepted_turn = turn_accepted["turn"]
    assert isinstance(accepted_turn, dict)
    assert accepted_turn["events_url"] == "/api/v1/conversations/123/turns/789/events"
    assert isinstance(accepted_turn["user_message"], dict)
    assert accepted_turn["final_message"] is None

    turn_list = http_golden["turn_list"]
    assert isinstance(turn_list, dict)
    assert "total_usage" not in turn_list
    assert set(turn_list.keys()) == {"items", "next_cursor", "active_turn_id"}

    turn_messages = http_golden["turn_messages"]
    assert isinstance(turn_messages, dict)
    step_items = turn_messages["items"]
    assert isinstance(step_items, list)
    assert step_items[0]["turn_id"] == "789"

    for key in (
        "assistant_persisted",
        "tool_persisted",
        "loop_completed",
        "loop_failed",
        "stream_reset",
    ):
        envelope = sse_golden[key]
        assert isinstance(envelope, dict)
        assert "request_message_id" not in envelope
        assert envelope["turn_id"] == "789"

    loop_completed = sse_golden["loop_completed"]
    assert isinstance(loop_completed, dict)
    loop_completed_data = loop_completed["data"]
    assert isinstance(loop_completed_data, dict)
    assert loop_completed_data["final_message_id"] == "459"
    assert loop_completed_data["model_calls"] == 2
    assert loop_completed_data["tool_calls"] == 1
    assert loop_completed_data["finished_at"] == "2026-07-25T12:00:03Z"

    loop_failed = sse_golden["loop_failed"]
    assert isinstance(loop_failed, dict)
    loop_failed_data = loop_failed["data"]
    assert isinstance(loop_failed_data, dict)
    assert loop_failed_data["model_calls"] == 1
    assert loop_failed_data["tool_calls"] == 0
    assert loop_failed_data["finished_at"] == "2026-07-25T12:00:03Z"

    events = trace_golden["events"]
    assert isinstance(events, list)
    assert all("request_message_id" not in event for event in events)
