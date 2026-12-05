"""Parallel Tool batch execution, ordered commit, and abort tests."""

import asyncio

import pytest
from backend.app.agent import (
    AgentExecutionContext,
    BaseToolExecutor,
    ToolExecutionResult,
    ToolInvocation,
)
from backend.app.agent.tools import (
    OrderedToolBatch,
    OrderedToolCoordinator,
    ParallelToolBatch,
    ParallelToolCoordinator,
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
            turn_id=4,
        ),
    )


def registry() -> ToolRegistry:
    return ToolRegistry(
        default_timeout_seconds=1,
        default_max_output_bytes=1_024,
    )


class BatchTrace:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.committed: list[str] = []

    def start(self, invocation: ToolInvocation) -> None:
        self.started.append(invocation.tool_call_id)

    async def commit(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> None:
        del result
        self.committed.append(invocation.tool_call_id)


class ControlledFatalExecutor(BaseToolExecutor):
    def __init__(
        self,
        *,
        fatal_started: asyncio.Event,
        other_started: asyncio.Event,
        release_fatal: asyncio.Event,
    ) -> None:
        self._fatal_started = fatal_started
        self._other_started = other_started
        self._release_fatal = release_fatal

    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        if invocation.name == "fatal":
            self._fatal_started.set()
            await self._release_fatal.wait()
            raise RuntimeError("fatal executor boundary")
        self._other_started.set()
        return ToolExecutionResult(success=True, content="{}")


def test_legacy_ordered_names_preserve_parallel_coordinator_compatibility() -> None:
    assert OrderedToolBatch is ParallelToolBatch
    assert OrderedToolCoordinator is ParallelToolCoordinator


@pytest.mark.asyncio
async def test_handlers_overlap_but_results_commit_in_index_order() -> None:
    tool_trace = ToolTrace()
    batch_trace = BatchTrace()
    slow_started = asyncio.Event()
    fast_started = asyncio.Event()
    release_slow = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            tool_trace,
            name="slow",
            started=slow_started,
            release=release_slow,
        )
    )
    tools.register(barrier_tool(tool_trace, name="fast", started=fast_started))
    slow = invocation(tool_call_id="call_slow", name="slow", index=0)
    fast = invocation(tool_call_id="call_fast", name="fast", index=1)
    batch = ParallelToolCoordinator().register_batch((slow, fast))

    slow_task = asyncio.create_task(
        batch.execute(
            slow,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await slow_started.wait()
    fast_task = asyncio.create_task(
        batch.execute(
            fast,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await fast_started.wait()

    assert "fast:end" in tool_trace.entries
    assert "slow:end" not in tool_trace.entries
    assert batch_trace.committed == []

    release_slow.set()
    await asyncio.gather(slow_task, fast_task)

    assert batch_trace.started == ["call_slow", "call_fast"]
    assert batch_trace.committed == ["call_slow", "call_fast"]


@pytest.mark.asyncio
async def test_recoverable_failure_does_not_abort_parallel_batch() -> None:
    tool_trace = ToolTrace()
    batch_trace = BatchTrace()
    next_started = asyncio.Event()
    tools = registry()
    tools.register(recoverable_failure_tool(name="failure"))
    tools.register(barrier_tool(tool_trace, name="next", started=next_started))
    failure = invocation(tool_call_id="call_failure", name="failure", index=0)
    next_call = invocation(tool_call_id="call_next", name="next", index=1)
    batch = ParallelToolCoordinator().register_batch((failure, next_call))

    failure_result, next_result = await asyncio.gather(
        batch.execute(
            failure,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        ),
        batch.execute(
            next_call,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        ),
    )

    assert failure_result.error_code == ToolErrorCode.EXECUTION_FAILED
    assert next_result.success
    assert next_started.is_set()
    assert batch_trace.committed == ["call_failure", "call_next"]


@pytest.mark.asyncio
async def test_cancel_aborts_batch_and_wakes_completed_commit_waiter() -> None:
    tool_trace = ToolTrace()
    batch_trace = BatchTrace()
    blocking_started = asyncio.Event()
    waiting_started = asyncio.Event()
    never_release = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            tool_trace,
            name="blocking",
            started=blocking_started,
            release=never_release,
        )
    )
    tools.register(barrier_tool(tool_trace, name="waiting", started=waiting_started))
    blocking = invocation(tool_call_id="call_blocking", name="blocking", index=0)
    waiting = invocation(tool_call_id="call_waiting", name="waiting", index=1)
    batch = ParallelToolCoordinator().register_batch((blocking, waiting))

    blocking_task = asyncio.create_task(
        batch.execute(
            blocking,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await blocking_started.wait()
    waiting_task = asyncio.create_task(
        batch.execute(
            waiting,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await waiting_started.wait()
    waiting_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await waiting_task
    never_release.set()
    with pytest.raises(ToolBatchAbortedError):
        await blocking_task
    assert batch_trace.committed == []


@pytest.mark.asyncio
async def test_fatal_executor_error_aborts_parallel_sibling() -> None:
    batch_trace = BatchTrace()
    fatal_started = asyncio.Event()
    other_started = asyncio.Event()
    release_fatal = asyncio.Event()
    executor = ControlledFatalExecutor(
        fatal_started=fatal_started,
        other_started=other_started,
        release_fatal=release_fatal,
    )
    fatal = invocation(tool_call_id="call_fatal", name="fatal", index=0)
    other = invocation(tool_call_id="call_other", name="other", index=1)
    batch = ParallelToolCoordinator().register_batch((fatal, other))

    fatal_task = asyncio.create_task(
        batch.execute(
            fatal,
            executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await fatal_started.wait()
    other_task = asyncio.create_task(
        batch.execute(
            other,
            executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await other_started.wait()
    release_fatal.set()

    with pytest.raises(RuntimeError, match="fatal executor boundary"):
        await fatal_task
    with pytest.raises(ToolBatchAbortedError):
        await other_task
    assert batch_trace.committed == []


def test_batch_rejects_duplicate_ids_and_indexes() -> None:
    coordinator = ParallelToolCoordinator()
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
            turn_id=9,
        ),
    )

    with pytest.raises(ToolBatchRegistrationError) as invalid_batch:
        ParallelToolCoordinator().register_batch((first, other_context))
    assert invalid_batch.value.code is ToolBatchErrorCode.INVALID_BATCH


@pytest.mark.asyncio
async def test_same_tool_call_cannot_enter_batch_twice() -> None:
    tool_trace = ToolTrace()
    batch_trace = BatchTrace()
    started = asyncio.Event()
    release = asyncio.Event()
    tools = registry()
    tools.register(
        barrier_tool(
            tool_trace,
            name="single",
            started=started,
            release=release,
        )
    )
    call = invocation(tool_call_id="call_single", name="single", index=0)
    batch = ParallelToolCoordinator().register_batch((call,))
    active = asyncio.create_task(
        batch.execute(
            call,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await started.wait()

    with pytest.raises(ToolBatchRegistrationError) as duplicate:
        await batch.execute(
            call,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    assert duplicate.value.code is ToolBatchErrorCode.DUPLICATE_CALL

    release.set()
    await active


@pytest.mark.asyncio
async def test_invalid_invocation_aborts_and_wakes_commit_waiter() -> None:
    tool_trace = ToolTrace()
    batch_trace = BatchTrace()
    waiter_started = asyncio.Event()
    tools = registry()
    tools.register(successful_tool(tool_trace))
    tools.register(barrier_tool(tool_trace, name="waiter", started=waiter_started))
    first = invocation(tool_call_id="call_first", name="echo", index=0)
    second = invocation(tool_call_id="call_second", name="waiter", index=1)
    mutated = first.model_copy(update={"arguments": '{"value":"changed"}'})
    batch = ParallelToolCoordinator().register_batch((first, second))
    waiter = asyncio.create_task(
        batch.execute(
            second,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    )
    await waiter_started.wait()

    with pytest.raises(ToolBatchRegistrationError) as mismatch:
        await batch.execute(
            mutated,
            tools.executor,
            on_start=batch_trace.start,
            commit_result=batch_trace.commit,
        )
    with pytest.raises(ToolBatchAbortedError) as aborted:
        await waiter

    assert mismatch.value.code is ToolBatchErrorCode.INVALID_BATCH
    assert aborted.value.code is ToolBatchErrorCode.ABORTED
    assert batch_trace.committed == []
