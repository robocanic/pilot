"""Shared internal primitives for Agent middleware."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from backend.app.agent.models import InternalAgentEvent
from backend.app.agent.tools.base import TOOL_JSON_OBJECT_ADAPTER
from langchain_core.messages import AIMessage
from langgraph.config import get_stream_writer
from pydantic import ValidationError


class AgentFatalError(RuntimeError):
    """Base client-safe fatal error for Agent middleware boundaries."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


@dataclass(frozen=True, slots=True)
class NormalizedToolCall:
    """Validated and canonically serialized Tool Call extracted from an AIMessage."""

    tool_call_id: str
    name: str
    arguments: str
    is_invalid: bool


def extract_normalized_tool_calls(
    message: AIMessage,
    *,
    error_factory: Callable[[str, str], Exception],
) -> tuple[NormalizedToolCall, ...]:
    """Validate and normalize valid and recoverable invalid Tool Calls once."""
    normalized: list[NormalizedToolCall] = []
    seen_ids: set[str] = set()
    for call in message.tool_calls:
        tool_call_id = call["id"]
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            raise error_factory(
                "agent_tool_call_id_missing",
                "The model returned a Tool Call without an identifier.",
            )
        if tool_call_id in seen_ids:
            raise error_factory(
                "agent_duplicate_tool_call_id",
                "The model returned duplicate Tool Call identifiers.",
            )
        seen_ids.add(tool_call_id)
        name = call["name"]
        if not isinstance(name, str) or not name.strip():
            raise error_factory(
                "agent_invalid_tool_call",
                "The model returned a malformed Tool Call.",
            )
        try:
            arguments = TOOL_JSON_OBJECT_ADAPTER.validate_python(call["args"])
        except ValidationError as exc:
            raise error_factory(
                "agent_invalid_tool_arguments",
                "The model returned invalid tool arguments.",
            ) from exc
        normalized.append(
            NormalizedToolCall(
                tool_call_id=tool_call_id,
                name=name,
                arguments=json.dumps(
                    arguments,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                is_invalid=False,
            )
        )

    for invalid_call in message.invalid_tool_calls:
        invalid_id = invalid_call.get("id")
        invalid_name = invalid_call.get("name")
        raw_args = invalid_call.get("args")
        if (
            not isinstance(invalid_id, str)
            or not invalid_id.strip()
            or not isinstance(invalid_name, str)
            or not invalid_name.strip()
        ):
            raise error_factory(
                "agent_invalid_tool_call",
                "The model returned a malformed Tool Call.",
            )
        if invalid_id in seen_ids:
            raise error_factory(
                "agent_duplicate_tool_call_id",
                "The model returned duplicate Tool Call identifiers.",
            )
        seen_ids.add(invalid_id)
        if raw_args is None:
            serialized_args = ""
        elif isinstance(raw_args, str):
            serialized_args = raw_args
        else:
            raise error_factory(
                "agent_invalid_tool_call",
                "The model returned a malformed Tool Call.",
            )
        normalized.append(
            NormalizedToolCall(
                tool_call_id=invalid_id,
                name=invalid_name,
                arguments=serialized_args,
                is_invalid=True,
            )
        )
    return tuple(normalized)


def write_internal_event(event: InternalAgentEvent) -> None:
    """Emit one validated internal event onto LangGraph's custom stream."""
    get_stream_writer()(event.model_dump(mode="json"))
