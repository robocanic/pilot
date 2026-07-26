"""Deterministic TaskRegistry lifecycle tests."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import override

import pytest
from backend.app.agent import AgentExecutionContext, AgentLoopLaunchRequest
from backend.app.agent.runner import AgentRunner
from backend.app.services.task_registry import (
    AgentLoopBusyError,
    AgentLoopLauncherClosedError,
    TaskRegistry,
)

pytestmark = pytest.mark.asyncio


class ControlledRunner(AgentRunner):
    def __init__(self, *, fail: bool = False) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.completed = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.fail = fail

    @override
    async def run(self, context: AgentExecutionContext) -> None:
        del context
        self.started.set()
        try:
            await self.release.wait()
            if self.fail:
                raise RuntimeError("private unhandled runner failure")
            self.completed.set()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise


class EventLogHandler(logging.Handler):
    def __init__(self, emitted: asyncio.Event) -> None:
        super().__init__()
        self._emitted = emitted

    def emit(self, record: logging.LogRecord) -> None:
        del record
        self._emitted.set()


def launch_request(conversation_id: int = 11) -> AgentLoopLaunchRequest:
    return AgentLoopLaunchRequest(
        context=AgentExecutionContext(
            user_id=1,
            conversation_id=conversation_id,
            request_message_id=21,
        )
    )


async def test_registry_rejects_duplicate_and_shutdown_cancels_owned_task() -> None:
    runner = ControlledRunner()
    registry = TaskRegistry(runner)
    registry.start(launch_request())
    await runner.started.wait()

    with pytest.raises(AgentLoopBusyError) as busy:
        registry.start(launch_request())
    assert busy.value.code == "conversation_agent_busy"
    assert registry.active_count == 1

    await registry.shutdown()

    assert runner.cancelled.is_set()
    assert registry.active_count == 0
    with pytest.raises(AgentLoopLauncherClosedError):
        registry.start(launch_request(conversation_id=12))


async def test_cancelling_launcher_caller_does_not_cancel_background_task() -> None:
    runner = ControlledRunner()
    registry = TaskRegistry(runner)
    caller_blocked = asyncio.Event()

    async def caller() -> None:
        registry.start(launch_request())
        caller_blocked.set()
        await asyncio.Event().wait()

    caller_task = asyncio.create_task(caller())
    await caller_blocked.wait()
    await runner.started.wait()
    caller_task.cancel()
    with suppress(asyncio.CancelledError):
        await caller_task

    assert not runner.cancelled.is_set()
    runner.release.set()
    await runner.completed.wait()
    await registry.shutdown()
    assert not runner.cancelled.is_set()


async def test_done_callback_observes_failure_and_removes_strong_reference() -> None:
    runner = ControlledRunner(fail=True)
    registry = TaskRegistry(runner)
    logged = asyncio.Event()
    logger = logging.getLogger("backend.app.services.task_registry")
    handler = EventLogHandler(logged)
    logger.addHandler(handler)
    try:
        registry.start(launch_request())
        await runner.started.wait()
        runner.release.set()
        await logged.wait()
    finally:
        logger.removeHandler(handler)

    assert registry.active_count == 0
    await registry.shutdown()
