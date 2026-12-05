"""Application-level parallel Tool execution with ordered result commits."""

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
    """Run one assistant message's Tool Calls concurrently and commit by index."""

    def __init__(self, invocations: Sequence[ToolInvocation]) -> None:
        if not invocations:
            raise ToolBatchRegistrationError(
                ToolBatchErrorCode.INVALID_BATCH,
                "Tool Call batch cannot be empty.",
            )
        ordered = tuple(invocations)
        expected_context = ordered[0].context
        positions: dict[str, int] = {}
        by_id: dict[str, ToolInvocation] = {}
        for expected_index, invocation in enumerate(ordered):
            if invocation.context != expected_context:
                raise ToolBatchRegistrationError(
                    ToolBatchErrorCode.INVALID_BATCH,
                    "Tool Call batch must belong to one Agent execution context.",
                )
            if invocation.index != expected_index:
                raise ToolBatchRegistrationError(
                    ToolBatchErrorCode.INVALID_BATCH,
                    "Tool Call batch indexes must be contiguous from 0.",
                )
            if invocation.tool_call_id in positions:
                raise ToolBatchRegistrationError(
                    ToolBatchErrorCode.DUPLICATE_CALL,
                    "Tool Call batch contains duplicate tool_call_id values.",
                )
            positions[invocation.tool_call_id] = expected_index
            by_id[invocation.tool_call_id] = invocation

        self._positions = positions
        self._invocations = by_id
        self._entered: set[str] = set()
        self._next_commit_position = 0
        self._aborted = False
        self._slot_events = tuple(asyncio.Event() for _ in ordered)
        self._slot_events[0].set()

    @property
    def is_aborted(self) -> bool:
        """Return whether this batch has been permanently aborted."""
        return self._aborted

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
            self._enter(invocation)
        except (ToolBatchRegistrationError, ToolBatchAbortedError):
            raise
        except asyncio.CancelledError:
            self.abort()
            raise

        try:
            on_start(invocation)
            result = await executor.execute(invocation)
            await self._wait_for_commit(invocation)
            await commit_result(invocation, result)
            self._finish_commit(invocation)
        except ToolBatchAbortedError:
            raise
        except asyncio.CancelledError:
            self.abort()
            raise
        except Exception:
            self.abort()
            raise
        return result

    def abort(self) -> None:
        """Synchronously wake all commit waiters and permanently fail this batch."""
        self._aborted = True
        for event in self._slot_events:
            event.set()

    def _enter(self, invocation: ToolInvocation) -> None:
        position = self._positions.get(invocation.tool_call_id)
        expected = self._invocations.get(invocation.tool_call_id)
        if (
            position is None
            or position != invocation.index
            or expected != invocation
        ):
            self.abort()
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
        await self._slot_events[position].wait()
        if self._aborted:
            raise ToolBatchAbortedError(
                ToolBatchErrorCode.ABORTED,
                "Tool Call batch was aborted.",
            )

    def _finish_commit(self, invocation: ToolInvocation) -> None:
        if self._aborted:
            raise ToolBatchAbortedError(
                ToolBatchErrorCode.ABORTED,
                "Tool Call batch was aborted.",
            )
        position = self._positions[invocation.tool_call_id]
        if position != self._next_commit_position:
            self.abort()
            raise ToolBatchAbortedError(
                ToolBatchErrorCode.ABORTED,
                "Tool Call batch committed out of order.",
            )
        self._next_commit_position += 1
        if self._next_commit_position < len(self._slot_events):
            self._slot_events[self._next_commit_position].set()


class ParallelToolCoordinator:
    """Create one isolated parallel coordinator per assistant Tool Call batch."""

    def register_batch(
        self,
        invocations: Sequence[ToolInvocation],
    ) -> ParallelToolBatch:
        return ParallelToolBatch(invocations)
