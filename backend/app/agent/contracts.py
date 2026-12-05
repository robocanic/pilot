"""Explicit runtime abstraction boundaries for the Agent subsystem."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import datetime

from backend.app.agent.models import (
    AgentExecutionContext,
    AgentLoopLaunchRequest,
    OutboundStreamEvent,
    PersistedMessage,
    ProviderConfig,
    ProviderState,
    ToolExecutionResult,
    ToolInvocation,
    TurnStreamState,
    TurnTerminalSummary,
    TurnUsage,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool


class BaseChatModelAdapter(ABC):
    @abstractmethod
    def create_model(self, config: ProviderConfig) -> BaseChatModel:
        """Create a LangChain model without exposing provider SDK objects."""

    @abstractmethod
    def restore_message(self, message: PersistedMessage) -> BaseMessage:
        """Restore a persisted message for the selected provider."""

    @abstractmethod
    def extract_provider_state(self, message: AIMessage) -> ProviderState | None:
        """Extract only continuation state required for a later provider call."""


class BaseMessagePersistence(ABC):
    @abstractmethod
    async def load_context(
        self,
        context: AgentExecutionContext,
    ) -> Sequence[PersistedMessage]:
        """Load ordered persisted context."""

    @abstractmethod
    async def persist_assistant(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
        *,
        first_token_at: datetime | None = None,
        step_usage: TurnUsage | None = None,
    ) -> tuple[PersistedMessage, TurnUsage | None]:
        """Persist an assistant message and return it with cumulative turn usage."""

    @abstractmethod
    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        """Persist exactly one Tool Message."""

    @abstractmethod
    async def complete_turn(
        self,
        context: AgentExecutionContext,
        *,
        final_message_id: int,
        first_token_at: datetime | None = None,
        finished_at: datetime | None = None,
    ) -> TurnTerminalSummary:
        """Atomically complete the turn and flip conversation status to idle."""

    @abstractmethod
    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
        *,
        first_token_at: datetime | None = None,
    ) -> TurnTerminalSummary | None:
        """Fail the loop, repair persisted dangling Tool Calls, and return terminal summary."""

    async def renew_lease(
        self,
        context: AgentExecutionContext,
        *,
        lease_owner: str,
        lease_ttl_seconds: float,
    ) -> bool:
        """Extend the active multi-worker Turn lease; returns False if lease was lost."""
        del context, lease_owner, lease_ttl_seconds
        return True


class BaseToolRegistry(ABC):
    @abstractmethod
    def snapshot(self, context: AgentExecutionContext) -> Sequence[BaseTool]:
        """Return the immutable Tool set for one Agent Loop."""


class BaseToolExecutor(ABC):
    @abstractmethod
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        """Validate and execute one Tool invocation."""


class BaseAgentEventSink(ABC):
    @abstractmethod
    async def append(self, event: OutboundStreamEvent) -> str:
        """Append one ordered event and return its infrastructure cursor."""


class BaseAgentEventSinkFactory(ABC):
    @abstractmethod
    def for_context(
        self,
        context: AgentExecutionContext,
    ) -> BaseAgentEventSink:
        """Return an event sink scoped to a single execution context."""


class BaseAgentLoopLauncher(ABC):
    @abstractmethod
    def start(self, request: AgentLoopLaunchRequest) -> None:
        """Schedule an already-committed Agent Loop without awaiting it."""


class BaseConversationStreamAccess(ABC):
    @abstractmethod
    async def get_turn_stream_state(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        """Return ownership and status for one fixed turn stream."""


class BaseCompletionIdFactory(ABC):
    @abstractmethod
    def create(self) -> str:
        """Create one public Completion ID per model invocation."""
