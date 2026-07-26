"""Expected trace fragments shared by Plan 02 tests."""

from collections.abc import Sequence

from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseCompletionIdFactory,
    BaseMessagePersistence,
    OutboundStreamEvent,
    PersistedMessage,
    ToolExecutionResult,
    ToolInvocation,
)
from langchain_core.messages import AIMessage

STREAM_MODES: tuple[str, ...] = ("messages", "updates", "custom")

DEFAULT_PARALLEL_SIDE_EFFECT_TRACE: tuple[str, ...] = (
    "slow:start",
    "fast:start",
    "fast:end",
    "slow:end",
)

ORDERED_SIDE_EFFECT_TRACE: tuple[str, ...] = (
    "slow:start",
    "slow:end",
    "fast:start",
    "fast:end",
)


class RecordingMessagePersistence(BaseMessagePersistence):
    """Test-only persistence fake with a stable, inspectable call trace."""

    def __init__(
        self,
        loaded: Sequence[PersistedMessage],
        persisted_response: PersistedMessage,
    ) -> None:
        self.loaded = tuple(loaded)
        self.persisted_response = persisted_response
        self.calls: list[str] = []

    async def load_context(
        self,
        context: AgentExecutionContext,
    ) -> Sequence[PersistedMessage]:
        self.calls.append(f"load:{context.conversation_id}")
        return self.loaded

    async def persist_assistant(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
    ) -> PersistedMessage:
        self.calls.append(
            f"assistant:{context.conversation_id}:{message.id}:{completion_id}"
        )
        return self.persisted_response

    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        self.calls.append(
            f"tool:{invocation.tool_call_id}:{result.success}"
        )
        return self.persisted_response

    async def persist_final_and_complete(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
    ) -> PersistedMessage:
        self.calls.append(
            f"final:{context.conversation_id}:{message.id}:{completion_id}"
        )
        return self.persisted_response

    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
    ) -> None:
        self.calls.append(f"fail:{context.conversation_id}:{code}:{message}")


class RecordingAgentEventSink(BaseAgentEventSink):
    """Test-only sink fake that assigns deterministic infrastructure cursors."""

    def __init__(self, *, fail_on_append: bool = False) -> None:
        self.events: list[OutboundStreamEvent] = []
        self.fail_on_append = fail_on_append

    async def append(self, event: OutboundStreamEvent) -> str:
        if self.fail_on_append:
            raise ConnectionError("scripted EventSink failure")
        self.events.append(event)
        return f"{len(self.events)}-0"


class SequenceCompletionIdFactory(BaseCompletionIdFactory):
    """Test-only deterministic Completion ID source."""

    def __init__(self, values: Sequence[str]) -> None:
        self._values = iter(values)

    def create(self) -> str:
        return next(self._values)
