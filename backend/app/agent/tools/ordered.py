"""Strict complete-execution ordering for one assistant Tool Call batch."""

import asyncio
from collections.abc import Sequence

from backend.app.agent.contracts import BaseToolExecutor
from backend.app.agent.models import ToolExecutionResult, ToolInvocation
from backend.app.agent.tools.base import (
    ToolBatchAbortedError,
    ToolBatchErrorCode,
    ToolBatchRegistrationError,
)


class OrderedToolBatch:
    """Coordinate concurrent wrapper coroutines using frozen Tool Call indexes."""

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
        self._next_position = 0
        self._started: set[str] = set()
        self._aborted = False

    async def execute(
        self,
        invocation: ToolInvocation,
        executor: BaseToolExecutor,
    ) -> ToolExecutionResult:
        """Wait for the exact array position, then execute through completion."""
        try:
            await self._wait_for_turn(invocation)
        except ToolBatchRegistrationError as exc:
            if exc.code is ToolBatchErrorCode.INVALID_BATCH:
                await self.abort()
            raise
        except ToolBatchAbortedError:
            raise
        except asyncio.CancelledError:
            await self.abort()
            raise

        try:
            result = await executor.execute(invocation)
        except asyncio.CancelledError:
            await self.abort()
            raise
        except Exception:
            await self.abort()
            raise
        await self._finish(invocation)
        return result

    async def abort(self) -> None:
        """Wake all waiters and permanently fail this batch."""
        async with self._condition:
            self._aborted = True
            self._condition.notify_all()

    async def _wait_for_turn(self, invocation: ToolInvocation) -> None:
        position = self._positions.get(invocation.tool_call_id)
        expected = self._invocations.get(invocation.tool_call_id)
        if (
            position is None
            or position != invocation.index
            or expected != invocation
        ):
            raise ToolBatchRegistrationError(
                ToolBatchErrorCode.INVALID_BATCH,
                "Invocation does not belong to this Tool Call batch.",
            )

        async with self._condition:
            if invocation.tool_call_id in self._started:
                raise ToolBatchRegistrationError(
                    ToolBatchErrorCode.DUPLICATE_CALL,
                    "Tool Call has already entered this batch.",
                )
            while position != self._next_position and not self._aborted:
                await self._condition.wait()
            if self._aborted:
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch was aborted.",
                )
            self._started.add(invocation.tool_call_id)

    async def _finish(self, invocation: ToolInvocation) -> None:
        async with self._condition:
            if self._aborted:
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch was aborted.",
                )
            position = self._positions[invocation.tool_call_id]
            if position != self._next_position:
                self._aborted = True
                self._condition.notify_all()
                raise ToolBatchAbortedError(
                    ToolBatchErrorCode.ABORTED,
                    "Tool Call batch finished out of order.",
                )
            self._next_position += 1
            self._condition.notify_all()


class OrderedToolCoordinator:
    """Create isolated coordinators after one complete assistant batch is known."""

    def register_batch(
        self,
        invocations: Sequence[ToolInvocation],
    ) -> OrderedToolBatch:
        """Validate and register a complete batch without retaining loop-global state."""
        return OrderedToolBatch(invocations)
