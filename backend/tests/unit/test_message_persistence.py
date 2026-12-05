"""Unit tests for assistant tool call validation before persistence."""

from __future__ import annotations

import pytest
from backend.app.agent.middleware.message_persistence import (
    AgentPersistenceError,
    _persisted_tool_calls,
)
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
