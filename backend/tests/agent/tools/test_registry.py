"""Explicit Registry and LangChain wrapper tests."""

import pytest
from backend.app.agent import AgentExecutionContext, ToolInvocation
from backend.app.agent.tools import ToolDefinition, ToolRegistrationError, ToolRegistry
from backend.tests.fakes.tools import FakeToolArguments, ToolTrace, successful_tool
from pydantic import BaseModel, ConfigDict, ValidationError


def context() -> AgentExecutionContext:
    return AgentExecutionContext(
        user_id=11,
        conversation_id=22,
        request_message_id=33,
        turn_id=44,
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
async def test_executor_injects_server_context_and_snapshot_preserves_schema() -> None:
    trace = ToolTrace()
    registry = ToolRegistry(
        default_timeout_seconds=1,
        default_max_output_bytes=1_024,
    )
    registry.register(successful_tool(trace))
    exec_context = context()
    tool = registry.snapshot(exec_context)[0]

    result = await registry.executor.execute(
        ToolInvocation(
            tool_call_id="call_echo",
            name="echo",
            arguments='{"value":"hello"}',
            index=0,
            context=exec_context,
        )
    )

    assert result.content == '{"echo":"hello"}'
    assert trace.entries == ["echo:hello"]
    assert trace.contexts == [exec_context]
    assert tool.args_schema is FakeToolArguments
    schema_props = tool.tool_call_schema.model_json_schema()["properties"]
    assert "value" in schema_props
    for reserved in ("user_id", "conversation_id", "request_message_id", "turn_id"):
        assert reserved not in schema_props


@pytest.mark.asyncio
async def test_registry_snapshot_langchain_tool_is_schema_only_stub() -> None:
    registry = ToolRegistry(
        default_timeout_seconds=1,
        default_max_output_bytes=1_024,
    )
    registry.register(successful_tool(ToolTrace()))
    lc_tool = registry.snapshot(context())[0]

    with pytest.raises(RuntimeError, match="ToolExecutionMiddleware"):
        await lc_tool.ainvoke({"value": "hello"})

    with pytest.raises(RuntimeError, match="ToolExecutionMiddleware"):
        await lc_tool.ainvoke(
            {
                "name": "echo",
                "args": {"value": "hello"},
                "id": "call_echo",
                "type": "tool_call",
            }
        )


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
