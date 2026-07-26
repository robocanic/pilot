"""Ordered Tool batch concurrency, failure, and cancellation tests."""

import asyncio

import pytest
from backend.app.agent import (
    AgentExecutionContext,
    BaseToolExecutor,
    ToolExecutionResult,
    ToolInvocation,
)
from backend.app.agent.tools import (
    OrderedToolCoordinator,
    ToolBatchAbortedError,
    ToolBatchErrorCode,
    ToolBatchRegistrationError,
    ToolErrorCode,
    ToolRegistry,
)
from backend.tests.fakes.tools import (
    ToolTrace,
    barrier_tool,
    recoverable_failure_tool,
    successful_tool,
)


def invocation(
    *,
    tool_call_id: str,
    name: str,
    index: int,
) -> ToolInvocation:
    return ToolInvocation(
        tool_call_id=tool_call_id,
        name=name,
        arguments='{"value":"test"}',
        index=index,
        context=AgentExecutionContext(
            user_id=1,
            conversation_id=2,
            request_message_id=3,
        ),
    )


def registry() -> ToolRegistry:
    return ToolRegistry(
        default_timeout_seconds=1,
        default_max_output_bytes=1_024,
    )


class FatalExecutor(BaseToolExecutor):
    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        del invocation
        raise RuntimeError("fatal executor boundary")


@pytest.mark.asyncio
async def test_concurrent_wrappers_execute_complete_effects_in_index_order() -> None:
    trace = ToolTrace()
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            trace,
            name="slow",
            started=first_started,
            release=release_first,
        )
    )
    tools.register(barrier_tool(trace, name="fast", started=second_started))
    first = invocation(tool_call_id="call_slow", name="slow", index=0)
    second = invocation(tool_call_id="call_fast", name="fast", index=1)
    batch = OrderedToolCoordinator().register_batch((first, second))

    second_task = asyncio.create_task(batch.execute(second, tools.executor))
    first_task = asyncio.create_task(batch.execute(first, tools.executor))
    await first_started.wait()
    assert not second_started.is_set()
    release_first.set()
    await asyncio.gather(first_task, second_task)

    assert trace.entries == ["slow:start", "slow:end", "fast:start", "fast:end"]


@pytest.mark.asyncio
async def test_recoverable_failure_releases_next_index() -> None:
    trace = ToolTrace()
    second_started = asyncio.Event()
    tools = registry()
    tools.register(recoverable_failure_tool(name="failure"))
    tools.register(barrier_tool(trace, name="next", started=second_started))
    first = invocation(tool_call_id="call_failure", name="failure", index=0)
    second = invocation(tool_call_id="call_next", name="next", index=1)
    batch = OrderedToolCoordinator().register_batch((first, second))

    first_result, second_result = await asyncio.gather(
        batch.execute(first, tools.executor),
        batch.execute(second, tools.executor),
    )

    assert first_result.error_code == ToolErrorCode.EXECUTION_FAILED
    assert second_result.success
    assert second_started.is_set()
    assert trace.entries == ["next:start", "next:end"]


@pytest.mark.asyncio
async def test_cancel_aborts_batch_and_wakes_waiter() -> None:
    trace = ToolTrace()
    first_started = asyncio.Event()
    never_release = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            trace,
            name="blocking",
            started=first_started,
            release=never_release,
        )
    )
    tools.register(successful_tool(trace, name="waiting"))
    first = invocation(tool_call_id="call_blocking", name="blocking", index=0)
    second = invocation(tool_call_id="call_waiting", name="waiting", index=1)
    batch = OrderedToolCoordinator().register_batch((first, second))

    waiting_task = asyncio.create_task(batch.execute(second, tools.executor))
    blocking_task = asyncio.create_task(batch.execute(first, tools.executor))
    await first_started.wait()
    blocking_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await blocking_task
    with pytest.raises(ToolBatchAbortedError) as aborted:
        await waiting_task
    assert aborted.value.code is ToolBatchErrorCode.ABORTED
    assert "waiting:test" not in trace.entries


@pytest.mark.asyncio
async def test_fatal_executor_error_aborts_batch_and_wakes_waiter() -> None:
    first = invocation(tool_call_id="call_fatal", name="fatal", index=0)
    second = invocation(tool_call_id="call_waiting", name="waiting", index=1)
    batch = OrderedToolCoordinator().register_batch((first, second))

    waiting_task = asyncio.create_task(batch.execute(second, FatalExecutor()))
    with pytest.raises(RuntimeError, match="fatal executor boundary"):
        await batch.execute(first, FatalExecutor())
    with pytest.raises(ToolBatchAbortedError):
        await waiting_task


@pytest.mark.asyncio
async def test_cancelled_waiter_aborts_batch_instead_of_leaving_a_gap() -> None:
    trace = ToolTrace()
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            trace,
            name="first",
            started=first_started,
            release=release_first,
        )
    )
    tools.register(successful_tool(trace, name="waiting"))
    first = invocation(tool_call_id="call_first", name="first", index=0)
    second = invocation(tool_call_id="call_waiting", name="waiting", index=1)
    batch = OrderedToolCoordinator().register_batch((first, second))
    waiting_entered = asyncio.Event()

    async def enter_waiting_call() -> ToolExecutionResult:
        waiting_entered.set()
        return await batch.execute(second, tools.executor)

    first_task = asyncio.create_task(batch.execute(first, tools.executor))
    waiting_task = asyncio.create_task(enter_waiting_call())
    await asyncio.gather(first_started.wait(), waiting_entered.wait())
    waiting_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting_task
    release_first.set()
    with pytest.raises(ToolBatchAbortedError):
        await first_task


def test_batch_rejects_duplicate_ids_indexes_and_duplicate_entry() -> None:
    coordinator = OrderedToolCoordinator()
    first = invocation(tool_call_id="call_same", name="first", index=0)
    duplicate_id = invocation(tool_call_id="call_same", name="second", index=1)
    duplicate_index = invocation(tool_call_id="call_other", name="second", index=0)

    with pytest.raises(ToolBatchRegistrationError) as duplicate_call:
        coordinator.register_batch((first, duplicate_id))
    assert duplicate_call.value.code is ToolBatchErrorCode.DUPLICATE_CALL

    with pytest.raises(ToolBatchRegistrationError) as invalid_batch:
        coordinator.register_batch((first, duplicate_index))
    assert invalid_batch.value.code is ToolBatchErrorCode.INVALID_BATCH


def test_batch_rejects_tool_calls_from_different_execution_contexts() -> None:
    first = invocation(tool_call_id="call_first", name="first", index=0)
    other_context = ToolInvocation(
        tool_call_id="call_second",
        name="second",
        arguments='{"value":"test"}',
        index=1,
        context=AgentExecutionContext(
            user_id=9,
            conversation_id=9,
            request_message_id=9,
        ),
    )

    with pytest.raises(ToolBatchRegistrationError) as invalid_batch:
        OrderedToolCoordinator().register_batch((first, other_context))
    assert invalid_batch.value.code is ToolBatchErrorCode.INVALID_BATCH


@pytest.mark.asyncio
async def test_same_tool_call_cannot_enter_batch_twice() -> None:
    trace = ToolTrace()
    started = asyncio.Event()
    release = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            trace,
            name="single",
            started=started,
            release=release,
        )
    )
    call = invocation(tool_call_id="call_single", name="single", index=0)
    batch = OrderedToolCoordinator().register_batch((call,))
    active = asyncio.create_task(batch.execute(call, tools.executor))
    await started.wait()

    with pytest.raises(ToolBatchRegistrationError) as duplicate:
        await batch.execute(call, tools.executor)
    assert duplicate.value.code is ToolBatchErrorCode.DUPLICATE_CALL

    release.set()
    await active


@pytest.mark.asyncio
async def test_batch_rejects_mutated_invocation_for_registered_call_id() -> None:
    trace = ToolTrace()
    tools = registry()
    tools.register(successful_tool(trace))
    original = invocation(tool_call_id="call_exact", name="echo", index=0)
    mutated = original.model_copy(update={"arguments": '{"value":"changed"}'})
    batch = OrderedToolCoordinator().register_batch((original,))

    with pytest.raises(ToolBatchRegistrationError) as mismatch:
        await batch.execute(mutated, tools.executor)

    assert mismatch.value.code is ToolBatchErrorCode.INVALID_BATCH
    assert trace.entries == []


@pytest.mark.asyncio
async def test_invalid_invocation_aborts_and_wakes_later_waiters() -> None:
    trace = ToolTrace()
    tools = registry()
    tools.register(successful_tool(trace))
    first = invocation(tool_call_id="call_first", name="echo", index=0)
    second = invocation(tool_call_id="call_second", name="echo", index=1)
    mutated = first.model_copy(update={"arguments": '{"value":"changed"}'})
    batch = OrderedToolCoordinator().register_batch((first, second))
    waiter_started = asyncio.Event()

    async def execute_second() -> ToolExecutionResult:
        waiter_started.set()
        return await batch.execute(second, tools.executor)

    waiter = asyncio.create_task(execute_second())
    await waiter_started.wait()

    with pytest.raises(ToolBatchRegistrationError) as mismatch:
        await batch.execute(mutated, tools.executor)
    with pytest.raises(ToolBatchAbortedError) as aborted:
        await waiter

    assert mismatch.value.code is ToolBatchErrorCode.INVALID_BATCH
    assert aborted.value.code is ToolBatchErrorCode.ABORTED
    assert trace.entries == []
