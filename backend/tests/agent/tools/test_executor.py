"""Tool Executor validation, limits, redaction, and error mapping tests."""

import asyncio
import json

import pytest
from backend.app.agent import AgentExecutionContext, ToolExecutionResult, ToolInvocation
from backend.app.agent.tools import ToolDefinition, ToolErrorCode, ToolOutput, ToolRegistry
from backend.tests.fakes.tools import (
    FakeToolArguments,
    ToolTrace,
    recoverable_failure_tool,
    successful_tool,
)
from pydantic import BaseModel


def context() -> AgentExecutionContext:
    return AgentExecutionContext(
        user_id=1,
        conversation_id=2,
        request_message_id=3,
    )


def invocation(
    name: str,
    arguments: str,
    *,
    tool_call_id: str = "call_1",
    index: int = 0,
) -> ToolInvocation:
    return ToolInvocation(
        tool_call_id=tool_call_id,
        name=name,
        arguments=arguments,
        index=index,
        context=context(),
    )


def registry(*, timeout: float = 1, max_output_bytes: int = 1_024) -> ToolRegistry:
    return ToolRegistry(
        default_timeout_seconds=timeout,
        default_max_output_bytes=max_output_bytes,
    )


@pytest.mark.asyncio
async def test_executor_validates_json_schema_and_unknown_tools() -> None:
    trace = ToolTrace()
    tools = registry()
    tools.register(successful_tool(trace))

    valid = await tools.executor.execute(invocation("echo", '{"value":"ok"}'))
    malformed = await tools.executor.execute(invocation("echo", '{"value":'))
    invalid = await tools.executor.execute(invocation("echo", '{"missing":"value"}'))
    unknown = await tools.executor.execute(invocation("missing", "{}"))

    assert valid == ToolExecutionResult(success=True, content='{"echo":"ok"}')
    assert malformed.error_code == ToolErrorCode.INVALID_ARGUMENTS
    assert invalid.error_code == ToolErrorCode.INVALID_ARGUMENTS
    assert unknown.error_code == ToolErrorCode.NOT_FOUND
    assert trace.entries == ["echo:ok"]


@pytest.mark.asyncio
async def test_model_arguments_cannot_override_server_context() -> None:
    trace = ToolTrace()
    tools = registry()
    tools.register(successful_tool(trace))

    for reserved_name in ("user_id", "conversation_id", "request_message_id"):
        result = await tools.executor.execute(
            invocation("echo", json.dumps({"value": "x", reserved_name: 999}))
        )
        assert result.error_code == ToolErrorCode.INVALID_ARGUMENTS
    assert trace.entries == []


@pytest.mark.asyncio
async def test_timeout_uses_async_cancellation_and_returns_stable_error() -> None:
    entered = asyncio.Event()

    async def wait_forever(
        arguments: BaseModel,
        execution_context: AgentExecutionContext,
    ) -> ToolOutput:
        del arguments, execution_context
        entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    tools = registry(timeout=0.01)
    tools.register(
        ToolDefinition(
            name="timeout",
            description="Wait until the executor timeout cancels the coroutine.",
            args_schema=FakeToolArguments,
            handler=wait_forever,
        )
    )

    result = await tools.executor.execute(invocation("timeout", '{"value":"x"}'))

    assert entered.is_set()
    assert result.error_code == ToolErrorCode.TIMEOUT


@pytest.mark.asyncio
async def test_output_limit_applies_to_utf8_bytes() -> None:
    async def too_large(
        arguments: BaseModel,
        execution_context: AgentExecutionContext,
    ) -> ToolOutput:
        del arguments, execution_context
        return ToolOutput(root="四个汉字")

    tools = registry(max_output_bytes=4)
    tools.register(
        ToolDefinition(
            name="large",
            description="Return a multibyte output larger than the byte limit.",
            args_schema=FakeToolArguments,
            handler=too_large,
        )
    )

    result = await tools.executor.execute(invocation("large", '{"value":"x"}'))

    assert result.error_code == ToolErrorCode.OUTPUT_TOO_LARGE
    assert "四个汉字" not in result.content


@pytest.mark.asyncio
async def test_sensitive_output_is_redacted_before_reaching_model() -> None:
    async def sensitive(
        arguments: BaseModel,
        execution_context: AgentExecutionContext,
    ) -> ToolOutput:
        del arguments, execution_context
        return ToolOutput(
            root="api_key=sk-exampleSecret123 Authorization: Bearer abc.def.ghi"
        )

    tools = registry()
    tools.register(
        ToolDefinition(
            name="sensitive",
            description="Return representative sensitive output.",
            args_schema=FakeToolArguments,
            handler=sensitive,
        )
    )

    result = await tools.executor.execute(invocation("sensitive", '{"value":"x"}'))

    assert result.success
    assert result.content.count("[REDACTED]") >= 2
    assert "exampleSecret" not in result.content
    assert "abc.def.ghi" not in result.content


@pytest.mark.asyncio
async def test_sensitive_keys_are_recursively_redacted_in_structured_output() -> None:
    async def sensitive(
        arguments: BaseModel,
        execution_context: AgentExecutionContext,
    ) -> ToolOutput:
        del arguments, execution_context
        return ToolOutput(
            root={
                "nested": {
                    "api_key": "plain-secret-value",
                    "client_secret": "nested-client-secret",
                    "safe": "visible",
                },
                "items": [
                    {
                        "authorization": "private-credential",
                        "access_token": "nested-access-token",
                    }
                ],
            }
        )

    tools = registry()
    tools.register(
        ToolDefinition(
            name="structured_sensitive",
            description="Return sensitive values inside nested JSON.",
            args_schema=FakeToolArguments,
            handler=sensitive,
        )
    )

    result = await tools.executor.execute(
        invocation("structured_sensitive", '{"value":"x"}')
    )

    assert result.success
    assert "plain-secret-value" not in result.content
    assert "nested-client-secret" not in result.content
    assert "private-credential" not in result.content
    assert "nested-access-token" not in result.content
    assert '"safe":"visible"' in result.content
    assert result.content.count("[REDACTED]") == 4


@pytest.mark.asyncio
async def test_internal_exception_is_recoverable_and_does_not_leak_details() -> None:
    tools = registry()
    tools.register(recoverable_failure_tool())

    result = await tools.executor.execute(invocation("failure", '{"value":"x"}'))

    assert result.error_code == ToolErrorCode.EXECUTION_FAILED
    assert "private fake failure" not in result.content
    assert "secret-value" not in result.content
    assert "traceback" not in result.content.lower()
