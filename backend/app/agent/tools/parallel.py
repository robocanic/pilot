"""Parallel Tool execution with deterministic result commit ordering."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from backend.app.agent.contracts import BaseToolExecutor
from backend.app.agent.models import ToolExecutionResult, ToolInvocation
from backend.app.agent.tools.base import (
    ToolBatchAbortedError,
    ToolBatchErrorCode,
    ToolBatchRegistrationError,
)

type ToolStartCallback = Callable[[ToolInvocation], None]
type ToolResultCommitter = Callable[
    [ToolInvocation, ToolExecutionResult],
    Awaitable[None],
]


class ParallelToolBatch:
    """Run handlers concurrently and commit their results by Tool Call index."""

    def __init__(self, invocations: Sequence[ToolInvocation]) -> None:
        ordered = tuple(sorted(invocations, key=lambda invocation: invocation.index))
        if not ordered:
            raise ToolBatchRegistrationError(
                ToolBatchErrorCode.INVALID_BATCH,
                "Tool Call batch cannot be empty.",
            )
        indexes = tuple(invocation.index for invocation in ordered)
        if indexes != tuple(range(len(ordered))):
            raise ToolBatchRegistrationError(
                ToolBatchErrorCode.INVALID_BATCH,
                "Tool Call indexes must be unique and contiguous from zero.",
            )
        tool_call_ids = tuple(invocation.tool_call_id for invocation in ordered)
        if len(set(tool_call_ids)) != len(tool_call_ids):
            raise ToolBatchRegistrationError(
                ToolBatchErrorCode.DUPLICATE_CALL,
                "Tool Call IDs must be unique within a batch.",
            )
        contexts = {invocation.context for invocation in ordered}
        if len(contexts) != 1:
            raise ToolBatchRegistrationError(
                ToolBatchErrorCode.INVALID_BATCH,
                "Tool Calls in a batch must share one execution context.",
            )

        self._positions = {
            invocation.tool_call_id: position
            for position, invocation in enumerate(ordered)
        }
        self._invocations = {
            invocation.tool_call_id: invocation for invocation in ordered
        }
        self._condition = asyncio.Condition()
        self._next_commit_position = 0
        self._entered: set[str] = set()
        self._aborted = False

    async def execute(
        self,
        invocation: ToolInvocation,
        executor: BaseToolExecutor,
        *,
        on_start: ToolStartCallback,
        commit_result: ToolResultCommitter,
    ) -> ToolExecutionResult:
        """Execute immediately, then wait to commit the result by array index."""
        try:
            await self._enter(invocation)
        except (ToolBatchRegistrationError, ToolBatchAbortedError):
            raise
        except asyncio.CancelledError:
            await self.abort()
            raise

        try:
            on_start(invocation)
            result = await executor.execute(invocation)
            await self._wait_for_commit(invocation)
            await commit_result(invocation, result)
            await self._finish_commit(invocation)
        except ToolBatchAbortedError:
            raise
        except asyncio.CancelledError:
            await self.abort()
            raise
        except Exception:
            await self.abort()
            raise
        return result

    async def abort(self) -> None:
        """Wake all commit waiters and permanently fail this batch."""
        async with self._condition:
            self._aborted = True
            self._condition.notify_all()

    async def _enter(self, invocation: ToolInvocation) -> None:
        position = self._positions.get(invocation.tool_call_id)
        expected = self._invocations.get(invocation.tool_call_id)

        async with self._condition:
            if (
                position is None
                or position != invocation.index
                or expected != invocation
            ):
                self._aborted = True
                self._condition.notify_all()
                raise ToolBatchRegistrationError(
                    ToolBatchErrorCode.INVALID_BATCH,
                    "Invocation does not belong to this Tool Call batch.",
                )
            if invocation.tool_call_id in self._entered:
                raise ToolBatchRegistrationError(
                    ToolBatchErrorCode.DUPLICATE_CALL,
                    "Tool Call has already entered this batch.",
                )
            if self._aborted:
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch was aborted.",
                )
            self._entered.add(invocation.tool_call_id)

    async def _wait_for_commit(self, invocation: ToolInvocation) -> None:
        position = self._positions[invocation.tool_call_id]
        async with self._condition:
            while position != self._next_commit_position and not self._aborted:
                await self._condition.wait()
            if self._aborted:
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch was aborted.",
                )

    async def _finish_commit(self, invocation: ToolInvocation) -> None:
        async with self._condition:
            if self._aborted:
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch was aborted.",
                )
            position = self._positions[invocation.tool_call_id]
            if position != self._next_commit_position:
                self._aborted = True
                self._condition.notify_all()
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch committed out of order.",
                )
            self._next_commit_position += 1
            self._condition.notify_all()


class ParallelToolCoordinator:
    """Create one isolated parallel coordinator per assistant Tool Call batch."""

    def register_batch(
        self,
        invocations: Sequence[ToolInvocation],
    ) -> ParallelToolBatch:
        """Validate and register one complete assistant Tool Call batch."""
        return ParallelToolBatch(invocations)
