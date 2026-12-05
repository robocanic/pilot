"""Expected trace fragments shared by contract and runner tests."""

from collections.abc import Sequence
from datetime import UTC, datetime

from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseAgentEventSinkFactory,
    BaseCompletionIdFactory,
    BaseMessagePersistence,
    OutboundStreamEvent,
    PersistedMessage,
    ToolExecutionResult,
    ToolInvocation,
    TurnStatus,
    TurnTerminalSummary,
    TurnUsage,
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
        self.cumulative_usage: TurnUsage | None = None
        self.model_calls = 0
        self.tool_calls = 0

    async def load_context(
        self,
        context: AgentExecutionContext,
    ) -> Sequence[PersistedMessage]:
        self.calls.append(f"load:{context.conversation_id}:{context.turn_id}")
        return self.loaded

    async def persist_assistant(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
        *,
        first_token_at: datetime | None = None,
        step_usage: TurnUsage | None = None,
    ) -> tuple[PersistedMessage, TurnUsage | None]:
        del first_token_at
        self.model_calls += 1
        self.calls.append(
            f"assistant:{context.conversation_id}:{context.turn_id}:{message.id}:{completion_id}"
        )
        if step_usage is not None:
            self.cumulative_usage = (
                step_usage
                if self.cumulative_usage is None
                else self.cumulative_usage.add(step_usage)
            )
        return self.persisted_response, self.cumulative_usage

    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        self.tool_calls += 1
        self.calls.append(f"tool:{invocation.tool_call_id}:{result.success}")
        return self.persisted_response

    async def complete_turn(
        self,
        context: AgentExecutionContext,
        *,
        final_message_id: int,
        first_token_at: datetime | None = None,
        finished_at: datetime | None = None,
    ) -> TurnTerminalSummary:
        self.calls.append(
            f"complete:{context.conversation_id}:{context.turn_id}:{final_message_id}"
        )
        return TurnTerminalSummary(
            turn_status=TurnStatus.COMPLETED,
            final_message_id=final_message_id,
            model_calls=self.model_calls,
            tool_calls=self.tool_calls,
            usage=self.cumulative_usage,
            first_token_at=first_token_at,
            finished_at=finished_at or datetime(2026, 7, 25, 12, 0, 3, tzinfo=UTC),
        )

    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
        *,
        first_token_at: datetime | None = None,
    ) -> TurnTerminalSummary | None:
        self.calls.append(
            f"fail:{context.conversation_id}:{context.turn_id}:{code}:{message}"
        )
        return TurnTerminalSummary(
            turn_status=TurnStatus.FAILED,
            final_message_id=None,
            model_calls=self.model_calls,
            tool_calls=self.tool_calls,
            usage=self.cumulative_usage,
            first_token_at=first_token_at,
            finished_at=datetime(2026, 7, 25, 12, 0, 3, tzinfo=UTC),
            error_code=code,
            error_message=message,
        )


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


class RecordingAgentEventSinkFactory(BaseAgentEventSinkFactory):
    """Test-only sink factory fake keyed by execution context turn_id."""

    def __init__(self, *, fail_on_append: bool = False) -> None:
        self._fail_on_append = fail_on_append
        self.sinks_by_turn: dict[int, RecordingAgentEventSink] = {}

    def for_context(
        self,
        context: AgentExecutionContext,
    ) -> BaseAgentEventSink:
        sink = self.sinks_by_turn.get(context.turn_id)
        if sink is None:
            sink = RecordingAgentEventSink(fail_on_append=self._fail_on_append)
            self.sinks_by_turn[context.turn_id] = sink
        return sink


class SequenceCompletionIdFactory(BaseCompletionIdFactory):
    """Test-only deterministic Completion ID source."""

    def __init__(self, values: Sequence[str]) -> None:
        self._values = iter(values)

    def create(self) -> str:
        return next(self._values)
