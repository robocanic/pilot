"""Explicit runtime abstraction boundaries for the Agent subsystem."""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from backend.app.agent.models import (
    AgentExecutionContext,
    AgentLoopLaunchRequest,
    ConversationStreamState,
    OutboundStreamEvent,
    PersistedMessage,
    ProviderConfig,
    ProviderState,
    ToolExecutionResult,
    ToolInvocation,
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
    ) -> PersistedMessage:
        """Persist a complete non-final assistant message."""

    @abstractmethod
    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        """Persist exactly one Tool Message."""

    @abstractmethod
    async def persist_final_and_complete(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
    ) -> PersistedMessage:
        """Atomically persist the final assistant message and idle status."""

    @abstractmethod
    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
    ) -> None:
        """Fail the loop and repair persisted dangling Tool Calls."""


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


class BaseAgentLoopLauncher(ABC):
    @abstractmethod
    def start(self, request: AgentLoopLaunchRequest) -> None:
        """Schedule an already-committed Agent Loop without awaiting it."""


class BaseConversationStreamAccess(ABC):
    @abstractmethod
    async def get_stream_state(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationStreamState | None:
        """Return only the ownership and close-state data needed by SSE."""


class BaseCompletionIdFactory(ABC):
    @abstractmethod
    def create(self) -> str:
        """Create one public Completion ID per model invocation."""
