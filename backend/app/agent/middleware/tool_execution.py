"""Ordered Tool execution, persistence, and internal lifecycle events."""

import json
from collections.abc import Awaitable, Callable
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
from backend.app.agent.tools.ordered import OrderedToolBatch, OrderedToolCoordinator
from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.config import get_stream_writer
from langgraph.types import Command
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class ToolExecutionMiddleware(AgentMiddleware[AgentState[None], None]):
    """Replace ToolNode execution with the application ordered executor."""

    def __init__(
        self,
        *,
        context: AgentExecutionContext,
        executor: BaseToolExecutor,
        persistence: BaseMessagePersistence,
        coordinator: OrderedToolCoordinator,
    ) -> None:
        self._context = context
        self._executor = executor
        self._persistence = persistence
        self._coordinator = coordinator
        self._pending: dict[str, tuple[ToolInvocation, OrderedToolBatch]] = {}

    def register_batch(self, message: AIMessage) -> None:
        invocations: list[ToolInvocation] = []
        for index, call in enumerate(message.tool_calls):
            tool_call_id = call["id"]
            if tool_call_id is None:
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
                    index=index,
                    context=self._context,
                )
            )
        batch = self._coordinator.register_batch(invocations)
        self._pending = {
            invocation.tool_call_id: (invocation, batch)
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
        invocation, batch = pending
        _validate_request(request, invocation)
        result = await batch.execute(
            invocation,
            _LifecycleToolExecutor(
                self._executor,
                self._persistence,
            ),
        )
        del self._pending[tool_call_id]
        return ToolMessage(
            content=result.content,
            tool_call_id=tool_call_id,
            name=invocation.name,
            status="success" if result.success else "error",
        )


class ToolExecutionStateError(RuntimeError):
    """Stable fatal error for graph/application Tool state mismatches."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


class _LifecycleToolExecutor(BaseToolExecutor):
    """Keep execution, persistence, and terminal events inside the ordered turn."""

    def __init__(
        self,
        delegate: BaseToolExecutor,
        persistence: BaseMessagePersistence,
    ) -> None:
        self._delegate = delegate
        self._persistence = persistence

    @override
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        _write_internal_event(
            InternalAgentEvent(
                root=InternalToolStarted(
                    invocation=invocation,
                )
            )
        )
        result = await self._delegate.execute(invocation)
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
        return result


def _validate_request(
    request: ToolCallRequest,
    invocation: ToolInvocation,
) -> None:
    try:
        arguments = _JSON_OBJECT.validate_python(request.tool_call["args"])
    except ValidationError as exc:
        raise ToolExecutionStateError(
            "agent_tool_request_invalid",
            "The Agent runtime supplied invalid Tool arguments.",
        ) from exc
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
