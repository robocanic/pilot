"""Strongly referenced in-process Agent Loop task lifecycle."""

import asyncio
import logging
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

    def __init__(self, runner: AgentRunner) -> None:
        self._runner = runner
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._closed = False

    @property
    def active_count(self) -> int:
        """Return the current number of strongly referenced live tasks."""
        return len(self._tasks)

    @override
    def start(self, request: AgentLoopLaunchRequest) -> None:
        if self._closed:
            raise AgentLoopLauncherClosedError()
        conversation_id = request.context.conversation_id
        existing = self._tasks.get(conversation_id)
        if existing is not None and not existing.done():
            raise AgentLoopBusyError()
        task = asyncio.create_task(
            self._runner.run(request.context),
            name=f"agent-loop-{conversation_id}",
        )
        self._tasks[conversation_id] = task
        task.add_done_callback(partial(self._on_done, conversation_id))

    async def shutdown(self) -> None:
        """Cancel and await every task owned by this process."""
        self._closed = True
        tasks = tuple(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    def _on_done(
        self,
        conversation_id: int,
        task: asyncio.Task[None],
    ) -> None:
        current = self._tasks.get(conversation_id)
        if current is task:
            del self._tasks[conversation_id]
        if task.cancelled():
            return
        exception = task.exception()
        if exception is not None:
            _LOGGER.error(
                "Agent Loop task ended outside its fatal boundary.",
                extra={"conversation_id": conversation_id},
            )
