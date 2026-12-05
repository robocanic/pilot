"""Unit tests for assistant tool call validation and persistence mappers."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from backend.app.agent import MessageRole, TurnStatus, TurnUsage
from backend.app.agent.middleware.message_persistence import (
    AgentPersistenceError,
    _persisted_tool_calls,
    _to_persisted,
    _to_terminal_summary,
)
from backend.app.db import MessageRecord, RecordStatus, TurnRecord
from langchain_core.messages import AIMessage, InvalidToolCall, ToolCall


def test_persisted_tool_calls_rejects_duplicate_ids_within_valid_tool_calls() -> None:
    message = AIMessage(
        id="dup-valid",
        content="",
        tool_calls=[
            ToolCall(id="call-1", name="echo", args={"value": "a"}, type="tool_call"),
            ToolCall(id="call-1", name="echo", args={"value": "b"}, type="tool_call"),
        ],
    )

    with pytest.raises(AgentPersistenceError) as exc_info:
        _persisted_tool_calls(message)

    assert exc_info.value.code == "agent_duplicate_tool_call_id"


def test_persisted_tool_calls_rejects_duplicate_ids_across_valid_and_invalid_calls() -> None:
    message = AIMessage(
        id="dup-mixed",
        content="",
        tool_calls=[
            ToolCall(id="call-1", name="echo", args={"value": "a"}, type="tool_call"),
        ],
        invalid_tool_calls=[
            InvalidToolCall(
                id="call-1",
                name="echo",
                args="{bad",
                error="invalid json",
                type="invalid_tool_call",
            ),
        ],
    )

    with pytest.raises(AgentPersistenceError) as exc_info:
        _persisted_tool_calls(message)

    assert exc_info.value.code == "agent_duplicate_tool_call_id"


def test_persisted_tool_calls_rejects_duplicate_ids_within_invalid_tool_calls() -> None:
    message = AIMessage(
        id="dup-invalid",
        content="",
        invalid_tool_calls=[
            InvalidToolCall(
                id="call-dup",
                name="echo",
                args="{bad1",
                error="invalid json",
                type="invalid_tool_call",
            ),
            InvalidToolCall(
                id="call-dup",
                name="echo",
                args="{bad2",
                error="invalid json",
                type="invalid_tool_call",
            ),
        ],
    )

    with pytest.raises(AgentPersistenceError) as exc_info:
        _persisted_tool_calls(message)

    assert exc_info.value.code == "agent_duplicate_tool_call_id"


def test_to_persisted_populates_created_at() -> None:
    ts = datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC)
    record = MessageRecord(
        id=457,
        user_id=1,
        conversation_id=123,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="hello",
        tool_calls=None,
        tool_call_id=None,
        request_message_id=456,
        turn_id=789,
        client_message_id=None,
        provider_state=None,
        metadata={},
        status=RecordStatus.NORMAL,
        created_at=ts,
        updated_at=ts,
    )

    persisted = _to_persisted(record)
    assert persisted.created_at == ts


def test_to_terminal_summary_maps_completed_and_failed_turns() -> None:
    started = datetime(2026, 7, 25, 12, 0, 0, tzinfo=UTC)
    first_token = datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC)
    finished = datetime(2026, 7, 25, 12, 0, 3, tzinfo=UTC)
    completed_turn = TurnRecord(
        id=789,
        user_id=1,
        conversation_id=123,
        turn_no=1,
        parent_turn_id=None,
        request_message_id=456,
        attempt_no=1,
        is_active=True,
        final_message_id=459,
        turn_status=TurnStatus.COMPLETED,
        provider="openai_chat_completions",
        model="scripted-test-model",
        started_at=started,
        first_token_at=first_token,
        finished_at=finished,
        model_calls=2,
        tool_calls=1,
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
        error_code=None,
        error_message=None,
        status=RecordStatus.NORMAL,
        created_at=started,
        updated_at=finished,
    )

    summary = _to_terminal_summary(completed_turn)
    assert summary.turn_status is TurnStatus.COMPLETED
    assert summary.final_message_id == 459
    assert summary.model_calls == 2
    assert summary.tool_calls == 1
    assert summary.usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    assert summary.first_token_at == first_token
    assert summary.finished_at == finished

    failed_turn = completed_turn.model_copy(
        update={
            "turn_status": TurnStatus.FAILED,
            "final_message_id": None,
            "error_code": "agent_execution_failed",
            "error_message": "Agent execution failed.",
        }
    )
    failed_summary = _to_terminal_summary(failed_turn)
    assert failed_summary.turn_status is TurnStatus.FAILED
    assert failed_summary.final_message_id is None
    assert failed_summary.error_code == "agent_execution_failed"
    assert failed_summary.error_message == "Agent execution failed."
