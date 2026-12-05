"""Parallel Tool execution with ordered persistence and lifecycle events."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import override

from backend.app.agent.contracts import (
    BaseMessagePersistence,
    BaseToolExecutor,
)
from backend.app.agent.models import (
    AgentExecutionContext,
    InternalAgentEvent,
    InternalMessagePersisted,
    InternalToolCompleted,
    InternalToolFailed,
    InternalToolStarted,
    ToolExecutionResult,
    ToolInvocation,
)
from backend.app.agent.tools.base import ToolErrorCode
from backend.app.agent.tools.parallel import ParallelToolBatch, ParallelToolCoordinator
from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.config import get_stream_writer
from langgraph.types import Command
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_INVALID_ARGUMENTS_RESULT = ToolExecutionResult(
    success=False,
    content=json.dumps(
        {
            "error": {
                "code": ToolErrorCode.INVALID_ARGUMENTS.value,
                "message": "The tool arguments are invalid.",
            }
        },
        separators=(",", ":"),
        sort_keys=True,
    ),
    error_code=ToolErrorCode.INVALID_ARGUMENTS.value,
)


@dataclass(frozen=True, slots=True)
class _PendingToolCall:
    invocation: ToolInvocation
    batch: ParallelToolBatch
    is_invalid_tool_call: bool


class _InvalidArgumentsExecutor(BaseToolExecutor):
    """Return the canonical invalid-arguments Tool result for malformed model calls."""

    @override
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        del invocation
        return _INVALID_ARGUMENTS_RESULT


_INVALID_ARGUMENTS_EXECUTOR = _InvalidArgumentsExecutor()


class ToolExecutionMiddleware(AgentMiddleware[AgentState[None], None]):
    """Replace ToolNode execution with parallel execution and ordered commits."""

    def __init__(
        self,
        *,
        context: AgentExecutionContext,
        executor: BaseToolExecutor,
        persistence: BaseMessagePersistence,
        coordinator: ParallelToolCoordinator,
    ) -> None:
        self._context = context
        self._executor = executor
        self._persistence = persistence
        self._coordinator = coordinator
        self._pending: dict[str, _PendingToolCall] = {}

    def register_batch(self, message: AIMessage) -> None:
        invocations: list[ToolInvocation] = []
        invalid_ids: set[str] = set()
        for call in message.tool_calls:
            tool_call_id = call["id"]
            if not isinstance(tool_call_id, str) or not tool_call_id.strip():
                raise ToolExecutionStateError(
                    "agent_tool_call_id_missing",
                    "The model returned a Tool Call without an identifier.",
                )
            invocations.append(
                ToolInvocation(
                    tool_call_id=tool_call_id,
                    name=call["name"],
                    arguments=json.dumps(
                        _JSON_OBJECT.validate_python(call["args"]),
                        ensure_ascii=False,
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                    index=len(invocations),
                    context=self._context,
                )
            )
        for invalid_call in message.invalid_tool_calls:
            tool_call_id = invalid_call.get("id")
            name = invalid_call.get("name")
            raw_args = invalid_call.get("args")
            if (
                not isinstance(tool_call_id, str)
                or not tool_call_id.strip()
                or not isinstance(name, str)
                or not name.strip()
            ):
                raise ToolExecutionStateError(
                    "agent_invalid_tool_call",
                    "The model returned a malformed Tool Call.",
                )
            if raw_args is None:
                arguments = ""
            elif isinstance(raw_args, str):
                arguments = raw_args
            else:
                raise ToolExecutionStateError(
                    "agent_invalid_tool_call",
                    "The model returned a malformed Tool Call.",
                )
            invalid_ids.add(tool_call_id)
            invocations.append(
                ToolInvocation(
                    tool_call_id=tool_call_id,
                    name=name,
                    arguments=arguments,
                    index=len(invocations),
                    context=self._context,
                )
            )
        batch = self._coordinator.register_batch(invocations)
        self._pending = {
            invocation.tool_call_id: _PendingToolCall(
                invocation=invocation,
                batch=batch,
                is_invalid_tool_call=invocation.tool_call_id in invalid_ids,
            )
            for invocation in invocations
        }

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[
            [ToolCallRequest],
            Awaitable[ToolMessage | Command[object]],
        ],
    ) -> ToolMessage | Command[object]:
        del handler
        tool_call_id = request.tool_call["id"]
        if tool_call_id is None:
            raise ToolExecutionStateError(
                "agent_tool_call_id_missing",
                "The Agent runtime scheduled a Tool Call without an identifier.",
            )
        pending = self._pending.get(tool_call_id)
        if pending is None:
            raise ToolExecutionStateError(
                "agent_tool_call_unregistered",
                "The Agent runtime scheduled an unregistered Tool Call.",
            )
        invocation = pending.invocation
        _validate_request(
            request,
            invocation,
            is_invalid_tool_call=pending.is_invalid_tool_call,
        )
        executor = (
            _INVALID_ARGUMENTS_EXECUTOR
            if pending.is_invalid_tool_call
            else self._executor
        )
        result = await pending.batch.execute(
            invocation,
            executor,
            on_start=_write_tool_started,
            commit_result=self._commit_result,
        )
        del self._pending[tool_call_id]
        return ToolMessage(
            content=result.content,
            tool_call_id=tool_call_id,
            name=invocation.name,
            status="success" if result.success else "error",
        )

    async def _commit_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> None:
        persisted = await self._persistence.persist_tool_result(invocation, result)
        _write_internal_event(
            InternalAgentEvent(
                root=InternalMessagePersisted(
                    message=persisted,
                )
            )
        )
        if result.success:
            terminal_event = InternalAgentEvent(
                root=InternalToolCompleted(
                    invocation=invocation,
                    result=result,
                    message=persisted,
                )
            )
        else:
            terminal_event = InternalAgentEvent(
                root=InternalToolFailed(
                    invocation=invocation,
                    result=result,
                    message=persisted,
                )
            )
        _write_internal_event(terminal_event)


class ToolExecutionStateError(RuntimeError):
    """Stable fatal error for graph/application Tool state mismatches."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


def _validate_request(
    request: ToolCallRequest,
    invocation: ToolInvocation,
    *,
    is_invalid_tool_call: bool,
) -> None:
    try:
        arguments = _JSON_OBJECT.validate_python(request.tool_call["args"])
    except ValidationError as exc:
        raise ToolExecutionStateError(
            "agent_tool_request_invalid",
            "The Agent runtime supplied invalid Tool arguments.",
        ) from exc
    if is_invalid_tool_call:
        if request.tool_call["name"] != invocation.name or arguments != {}:
            raise ToolExecutionStateError(
                "agent_tool_request_mismatch",
                "The Agent runtime changed a registered Tool Call.",
            )
        return
    normalized = json.dumps(
        arguments,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    if (
        request.tool_call["name"] != invocation.name
        or normalized != invocation.arguments
    ):
        raise ToolExecutionStateError(
            "agent_tool_request_mismatch",
            "The Agent runtime changed a registered Tool Call.",
        )


def _write_internal_event(event: InternalAgentEvent) -> None:
    get_stream_writer()(event.model_dump(mode="json"))


def _write_tool_started(invocation: ToolInvocation) -> None:
    _write_internal_event(
        InternalAgentEvent(
            root=InternalToolStarted(
                invocation=invocation,
            )
        )
    )
