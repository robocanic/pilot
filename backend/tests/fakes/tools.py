"""Test-only Tool definitions with deterministic barriers and traces."""

import asyncio

from backend.app.agent import AgentExecutionContext
from backend.app.agent.tools import ToolDefinition, ToolOutput
from pydantic import BaseModel, ConfigDict, Field


class FakeToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1)


class ToolTrace:
    """Record observable Tool effects without touching external resources."""

    def __init__(self) -> None:
        self.entries: list[str] = []
        self.contexts: list[AgentExecutionContext] = []


def successful_tool(trace: ToolTrace, *, name: str = "echo") -> ToolDefinition:
    async def execute(
        arguments: BaseModel,
        context: AgentExecutionContext,
    ) -> ToolOutput:
        parsed = FakeToolArguments.model_validate(arguments)
        trace.entries.append(f"{name}:{parsed.value}")
        trace.contexts.append(context)
        return ToolOutput(root={"echo": parsed.value})

    return ToolDefinition(
        name=name,
        description="Return the supplied test value.",
        args_schema=FakeToolArguments,
        handler=execute,
    )


def barrier_tool(
    trace: ToolTrace,
    *,
    name: str,
    started: asyncio.Event,
    release: asyncio.Event | None = None,
) -> ToolDefinition:
    async def execute(
        arguments: BaseModel,
        context: AgentExecutionContext,
    ) -> ToolOutput:
        parsed = FakeToolArguments.model_validate(arguments)
        trace.entries.append(f"{name}:start")
        trace.contexts.append(context)
        started.set()
        if release is not None:
            await release.wait()
        trace.entries.append(f"{name}:end")
        return ToolOutput(root={"value": parsed.value})

    return ToolDefinition(
        name=name,
        description=f"Deterministic {name} ordering fixture.",
        args_schema=FakeToolArguments,
        handler=execute,
    )


def recoverable_failure_tool(*, name: str = "failure") -> ToolDefinition:
    async def execute(
        arguments: BaseModel,
        context: AgentExecutionContext,
    ) -> ToolOutput:
        del arguments, context
        raise RuntimeError("private fake failure with secret-value")

    return ToolDefinition(
        name=name,
        description="Raise a private test exception.",
        args_schema=FakeToolArguments,
        handler=execute,
    )
