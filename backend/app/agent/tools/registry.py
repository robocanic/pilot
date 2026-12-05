"""Explicit application Tool registration and LangChain conversion."""

from collections.abc import Sequence
from types import MappingProxyType

from backend.app.agent.contracts import (
    BaseToolExecutor,
    BaseToolRegistry,
)
from backend.app.agent.models import AgentExecutionContext
from backend.app.agent.tools.base import ToolDefinition, ToolRegistrationError
from backend.app.agent.tools.executor import ToolExecutor
from langchain_core.tools import BaseTool, StructuredTool


class ToolRegistry(BaseToolRegistry):
    """Insertion-ordered Registry containing only explicitly registered Tools."""

    def __init__(
        self,
        *,
        default_timeout_seconds: float,
        default_max_output_bytes: int,
    ) -> None:
        self._definitions: dict[str, ToolDefinition] = {}
        self._cached_snapshot: tuple[BaseTool, ...] | None = None
        self._executor = ToolExecutor(
            MappingProxyType(self._definitions),
            default_timeout_seconds=default_timeout_seconds,
            default_max_output_bytes=default_max_output_bytes,
        )

    @property
    def executor(self) -> BaseToolExecutor:
        """Return the executor paired with this Registry's definitions."""
        return self._executor

    def register(self, definition: ToolDefinition) -> None:
        """Register exactly one definition and reject duplicate stable names."""
        if definition.name in self._definitions:
            raise ToolRegistrationError(f"Tool is already registered: {definition.name}")
        self._definitions[definition.name] = definition
        self._cached_snapshot = None

    def snapshot(self, context: AgentExecutionContext) -> Sequence[BaseTool]:
        """Return an immutable, insertion-ordered LangChain Tool view."""
        del context
        if self._cached_snapshot is None:
            self._cached_snapshot = tuple(
                self._as_langchain_tool(definition)
                for definition in self._definitions.values()
            )
        return self._cached_snapshot

    def _as_langchain_tool(
        self,
        definition: ToolDefinition,
    ) -> BaseTool:
        async def invoke(**_arguments: object) -> str:
            raise RuntimeError("Tool must execute through ToolExecutionMiddleware.")

        return StructuredTool.from_function(
            coroutine=invoke,
            name=definition.name,
            description=definition.description,
            args_schema=definition.args_schema,
        )
