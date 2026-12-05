"""Stable per-loop model and Tool Call limits."""

from collections.abc import Awaitable, Callable
from typing import override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage
from langgraph.runtime import Runtime


class AgentLimitError(RuntimeError):
    """A client-safe fatal loop limit error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


class LimitMiddleware(AgentMiddleware[AgentState[None], None]):
    """Enforce hard limits without exposing framework exception text."""

    def __init__(
        self,
        *,
        max_model_calls: int,
        max_tool_calls: int,
    ) -> None:
        if max_model_calls < 1:
            raise ValueError("max_model_calls must be positive")
        if max_tool_calls < 1:
            raise ValueError("max_tool_calls must be positive")
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._model_calls = 0
        self._tool_calls = 0

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest[None],
        handler: Callable[[ModelRequest[None]], Awaitable[ModelResponse[None]]],
    ) -> ModelResponse[None] | AIMessage:
        if self._model_calls >= self._max_model_calls:
            raise AgentLimitError(
                "agent_model_call_limit",
                "The agent exceeded its model call limit.",
            )
        self._model_calls += 1
        return await handler(request)

    @override
    async def aafter_model(
        self,
        state: AgentState[None],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        del runtime
        message = state["messages"][-1]
        if not isinstance(message, AIMessage):
            raise AgentLimitError(
                "agent_invalid_model_response",
                "The model returned an invalid assistant message.",
            )
        self._tool_calls += len(message.tool_calls) + len(message.invalid_tool_calls)
        if self._tool_calls > self._max_tool_calls:
            raise AgentLimitError(
                "agent_tool_call_limit",
                "The agent exceeded its tool call limit.",
            )
        return None
