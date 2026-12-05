"""Strongly referenced in-process Agent Loop task lifecycle."""

import asyncio
import logging
import math
from functools import partial
from http import HTTPStatus
from typing import override

from backend.app.agent import (
    AgentLoopLaunchRequest,
    BaseAgentLoopLauncher,
)
from backend.app.agent.runner import AgentRunner
from backend.app.common.errors import AppError

_LOGGER = logging.getLogger(__name__)


class AgentLoopBusyError(AppError):
    """A Conversation already has an active in-process Agent task."""

    def __init__(self) -> None:
        super().__init__(
            code="conversation_agent_busy",
            message="This conversation already has a running agent loop.",
            http_status=HTTPStatus.CONFLICT,
        )


class AgentLoopLauncherClosedError(AppError):
    """The application is shutting down and no longer accepts tasks."""

    def __init__(self) -> None:
        super().__init__(
            code="agent_launcher_closed",
            message="The agent launcher is shutting down.",
            http_status=HTTPStatus.SERVICE_UNAVAILABLE,
        )


class TaskRegistry(BaseAgentLoopLauncher):
    """Launch, retain, deduplicate, observe, and stop Agent Loop tasks."""

    def __init__(
        self,
        runner: AgentRunner,
        *,
        shutdown_timeout_seconds: float = 10.0,
    ) -> None:
        if not math.isfinite(shutdown_timeout_seconds) or shutdown_timeout_seconds <= 0:
            raise ValueError("shutdown_timeout_seconds must be positive")
        self._runner = runner
        self._shutdown_timeout_seconds = shutdown_timeout_seconds
        self._active_tasks: dict[int, asyncio.Task[None]] = {}
        self._draining_tasks: set[asyncio.Task[None]] = set()
        self._closed = False

    @property
    def active_count(self) -> int:
        """Return the current number of strongly referenced live tasks."""
        return len(self._active_tasks) + len(self._draining_tasks)

    @override
    def start(self, request: AgentLoopLaunchRequest) -> None:
        if self._closed:
            raise AgentLoopLauncherClosedError()
        conversation_id = request.context.conversation_id
        existing = self._active_tasks.get(conversation_id)
        if existing is not None and not existing.done():
            raise AgentLoopBusyError()

        task: asyncio.Task[None]

        def release_active_slot() -> None:
            if self._active_tasks.get(conversation_id) is task:
                del self._active_tasks[conversation_id]
                if not task.done():
                    self._draining_tasks.add(task)

        task = asyncio.create_task(
            self._runner.run(
                request.context,
                on_before_complete=release_active_slot,
            ),
            name=f"agent-loop-{conversation_id}-turn-{request.context.turn_id}",
        )
        self._active_tasks[conversation_id] = task
        task.add_done_callback(partial(self._on_done, conversation_id))

    async def shutdown(self, *, timeout_seconds: float | None = None) -> None:
        """Cancel and await every task owned by this process within a bounded timeout."""
        timeout = (
            self._shutdown_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._closed = True
        tasks = set(self._active_tasks.values()) | set(self._draining_tasks)
        for task in tasks:
            task.cancel()
        pending: set[asyncio.Task[None]] = set()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=timeout)
            for task in done:
                if not task.cancelled():
                    _ = task.exception()
            if pending:
                remaining_count = len(pending)
                _LOGGER.warning(
                    "TaskRegistry shutdown timed out waiting for Agent Loop tasks "
                    "(remaining_count=%s)",
                    remaining_count,
                    extra={"remaining_count": remaining_count},
                )
        self._active_tasks.clear()
        self._draining_tasks.clear()
        # Retain strong references to still-running tasks until _on_done removes them.
        self._draining_tasks.update(task for task in pending if not task.done())

    def _on_done(
        self,
        conversation_id: int,
        task: asyncio.Task[None],
    ) -> None:
        current = self._active_tasks.get(conversation_id)
        if current is task:
            del self._active_tasks[conversation_id]
        self._draining_tasks.discard(task)
        if task.cancelled():
            return
        exception = task.exception()
        if exception is not None:
            _LOGGER.error(
                "Agent Loop task ended outside its fatal boundary.",
                extra={"conversation_id": conversation_id},
            )
