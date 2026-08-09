"""Explicit application Tool registration and LangChain conversion."""

from collections.abc import Sequence
from typing import Annotated

from backend.app.agent.contracts import (
    BaseToolExecutor,
    BaseToolRegistry,
)
from backend.app.agent.models import (
    AgentExecutionContext,
    ToolInvocation,
)
from backend.app.agent.tools.base import ToolDefinition, ToolRegistrationError
from backend.app.agent.tools.executor import ToolExecutor
from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool


class ToolRegistry(BaseToolRegistry):
    """Insertion-ordered Registry containing only explicitly registered Tools."""

    def __init__(
        self,
        *,
        default_timeout_seconds: float,
        default_max_output_bytes: int,
    ) -> None:
        self._definitions: dict[str, ToolDefinition] = {}
        self._executor = ToolExecutor(
            self._definitions,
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

    def snapshot(self, context: AgentExecutionContext) -> Sequence[BaseTool]:
        """Return an immutable, insertion-ordered LangChain Tool view."""
        return tuple(
            self._as_langchain_tool(definition, context)
            for definition in self._definitions.values()
        )

    def _as_langchain_tool(
        self,
        definition: ToolDefinition,
        context: AgentExecutionContext,
    ) -> BaseTool:
        async def invoke(
            *,
            tool_call_id: Annotated[str, InjectedToolCallId],
            **arguments: object,
        ) -> str:
            validated = definition.args_schema.model_validate(arguments)
            invocation = ToolInvocation(
                tool_call_id=tool_call_id,
                name=definition.name,
                arguments=validated.model_dump_json(),
                # LangChain injects the call ID but not its assistant-array index.
                # Plan 08 supplies the real index to OrderedToolBatch before this handler runs.
                index=0,
                context=context,
            )
            result = await self._executor.execute(invocation)
            return result.content

        return StructuredTool.from_function(
            coroutine=invoke,
            name=definition.name,
            description=definition.description,
            args_schema=definition.args_schema,
        )
