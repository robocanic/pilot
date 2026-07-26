"""Explicit Registry and LangChain wrapper tests."""

import pytest
from backend.app.agent import AgentExecutionContext
from backend.app.agent.tools import ToolDefinition, ToolRegistrationError, ToolRegistry
from backend.tests.fakes.tools import ToolTrace, successful_tool
from pydantic import BaseModel, ConfigDict, ValidationError


def context() -> AgentExecutionContext:
    return AgentExecutionContext(
        user_id=11,
        conversation_id=22,
        request_message_id=33,
    )


def test_registry_is_explicit_rejects_duplicates_and_snapshots_stably() -> None:
    registry = ToolRegistry(
        default_timeout_seconds=1,
        default_max_output_bytes=1_024,
    )
    assert registry.snapshot(context()) == ()

    registry.register(successful_tool(ToolTrace(), name="first"))
    first_snapshot = registry.snapshot(context())
    registry.register(successful_tool(ToolTrace(), name="second"))

    assert tuple(tool.name for tool in first_snapshot) == ("first",)
    assert tuple(tool.name for tool in registry.snapshot(context())) == ("first", "second")
    with pytest.raises(ToolRegistrationError, match="already registered"):
        registry.register(successful_tool(ToolTrace(), name="first"))


@pytest.mark.asyncio
async def test_langchain_wrapper_injects_server_context_and_real_tool_call_id() -> None:
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=1,
        default_max_output_bytes=1_024,
    )
    registry.register(successful_tool(trace))
    tool = registry.snapshot(context())[0]

    result = await tool.ainvoke(
        {
            "name": "echo",
            "args": {"value": "hello"},
            "id": "call_echo",
            "type": "tool_call",
        }
    )

    assert result.content == '{"echo":"hello"}'
    assert result.tool_call_id == "call_echo"
    assert trace.entries == ["echo:hello"]
    assert trace.contexts == [context()]
    assert "user_id" not in tool.tool_call_schema.model_json_schema()["properties"]


def test_definition_requires_forbidden_extras_and_reserves_context_fields() -> None:
    class OpenArguments(BaseModel):
        value: str

    class ContextArguments(BaseModel):
        model_config = ConfigDict(extra="forbid")

        user_id: int

    async def execute(
        arguments: BaseModel,
        execution_context: AgentExecutionContext,
    ) -> object:
        del arguments, execution_context
        return object()

    with pytest.raises(ValidationError, match="extra='forbid'"):
        ToolDefinition(
            name="open",
            description="Invalid open argument schema.",
            args_schema=OpenArguments,
            handler=execute,
        )
    with pytest.raises(ValidationError, match="reserved context fields"):
        ToolDefinition(
            name="context",
            description="Invalid context field.",
            args_schema=ContextArguments,
            handler=execute,
        )
