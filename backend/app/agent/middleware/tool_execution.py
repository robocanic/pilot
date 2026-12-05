"""Parallel Tool execution with ordered persistence and lifecycle events."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import override

from backend.app.agent.contracts import (
    BaseMessagePersistence,
    BaseToolExecutor,
)
from backend.app.agent.middleware._common import (
    AgentFatalError,
    NormalizedToolCall,
    extract_normalized_tool_calls,
    write_internal_event,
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
from backend.app.agent.tools.base import (
    TOOL_JSON_OBJECT_ADAPTER,
    ToolErrorCode,
    tool_error_result,
)
from backend.app.agent.tools.parallel import ParallelToolBatch, ParallelToolCoordinator
from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command
from pydantic import ValidationError

_INVALID_ARGUMENTS_RESULT = tool_error_result(ToolErrorCode.INVALID_ARGUMENTS)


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
        normalized = extract_normalized_tool_calls(
            message,
            error_factory=ToolExecutionStateError,
        )
        self.register_normalized_batch(normalized)

    def register_normalized_batch(
        self,
        normalized_calls: Sequence[NormalizedToolCall],
    ) -> None:
        if self._pending:
            for leftover in self._pending.values():
                leftover.batch.abort()
            self._pending.clear()
            raise ToolExecutionStateError(
                "agent_tool_batch_undrained",
                "A previous Tool Call batch did not finish before a new batch started.",
            )
        invocations: list[ToolInvocation] = []
        invalid_ids: set[str] = set()
        for index, call in enumerate(normalized_calls):
            if call.is_invalid:
                invalid_ids.add(call.tool_call_id)
            invocations.append(
                ToolInvocation(
                    tool_call_id=call.tool_call_id,
                    name=call.name,
                    arguments=call.arguments,
                    index=index,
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
        pending = self._pending.pop(tool_call_id, None)
        if pending is None:
            raise ToolExecutionStateError(
                "agent_tool_call_unregistered",
                "The Agent runtime scheduled an unregistered Tool Call.",
            )
        invocation = pending.invocation
        try:
            _validate_request(
                request,
                invocation,
                is_invalid_tool_call=pending.is_invalid_tool_call,
            )
        except BaseException:
            pending.batch.abort()
            raise
        executor = (
            _INVALID_ARGUMENTS_EXECUTOR
            if pending.is_invalid_tool_call
            else self._executor
        )
        result = await pending.batch.execute(
            invocation,
            executor,
            on_start=_write_tool_started,
            commit_result=partial(self._commit_result, batch=pending.batch),
        )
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
        *,
        batch: ParallelToolBatch,
    ) -> None:
        persisted = await self._persistence.persist_tool_result(invocation, result)
        if batch.is_aborted:
            return
        write_internal_event(
            InternalAgentEvent(
                root=InternalMessagePersisted(
                    message=persisted,
                )
            )
        )
        if result.success:
            terminal_event = InternalAgentEvent(
                root=InternalToolCompleted(
                    tool_call_id=invocation.tool_call_id,
                    message_id=persisted.id,
                )
            )
        else:
            if result.error_code is None:
                raise ToolExecutionStateError(
                    "agent_tool_error_code_missing",
                    "A failed Tool result omitted its stable error code.",
                )
            terminal_event = InternalAgentEvent(
                root=InternalToolFailed(
                    tool_call_id=invocation.tool_call_id,
                    message_id=persisted.id,
                    error_code=result.error_code,
                )
            )
        write_internal_event(terminal_event)


class ToolExecutionStateError(AgentFatalError):
    """Stable fatal error for graph/application Tool state mismatches."""


def _validate_request(
    request: ToolCallRequest,
    invocation: ToolInvocation,
    *,
    is_invalid_tool_call: bool,
) -> None:
    try:
        arguments = TOOL_JSON_OBJECT_ADAPTER.validate_python(request.tool_call["args"])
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


def _write_tool_started(invocation: ToolInvocation) -> None:
    write_internal_event(
        InternalAgentEvent(
            root=InternalToolStarted(
                invocation=invocation,
            )
        )
    )
