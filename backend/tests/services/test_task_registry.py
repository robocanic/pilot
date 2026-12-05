"""Deterministic TaskRegistry lifecycle tests."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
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
    async def run(
        self,
        context: AgentExecutionContext,
        *,
        on_before_complete: Callable[[], None] | None = None,
    ) -> None:
        del context, on_before_complete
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
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        self._emitted.set()


def launch_request(
    conversation_id: int = 11,
    turn_id: int = 31,
) -> AgentLoopLaunchRequest:
    return AgentLoopLaunchRequest(
        context=AgentExecutionContext(
            user_id=1,
            conversation_id=conversation_id,
            request_message_id=21,
            turn_id=turn_id,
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


async def test_task_registry_allows_next_turn_after_on_before_complete_and_bounds_shutdown() -> None:
    turn1_started = asyncio.Event()
    allow_before_complete = asyncio.Event()
    turn1_draining = asyncio.Event()
    finish_turn1_drain = asyncio.Event()
    turn2_started = asyncio.Event()
    finish_turn2 = asyncio.Event()

    class DrainingRunner(AgentRunner):
        def __init__(self) -> None:
            self.started_turns: list[int] = []

        @override
        async def run(
            self,
            context: AgentExecutionContext,
            *,
            on_before_complete: Callable[[], None] | None = None,
        ) -> None:
            self.started_turns.append(context.turn_id)
            if context.turn_id == 1:
                turn1_started.set()
                await allow_before_complete.wait()
                assert on_before_complete is not None
                on_before_complete()
                turn1_draining.set()
                await finish_turn1_drain.wait()
                return
            turn2_started.set()
            await finish_turn2.wait()

    draining_runner = DrainingRunner()
    registry = TaskRegistry(draining_runner)
    registry.start(launch_request(conversation_id=11, turn_id=1))
    await turn1_started.wait()
    assert registry.active_count == 1

    with pytest.raises(AgentLoopBusyError):
        registry.start(launch_request(conversation_id=11, turn_id=2))

    allow_before_complete.set()
    await turn1_draining.wait()
    assert registry.active_count == 1

    registry.start(launch_request(conversation_id=11, turn_id=2))
    await turn2_started.wait()
    assert registry.active_count == 2
    assert draining_runner.started_turns == [1, 2]

    with pytest.raises(AgentLoopBusyError):
        registry.start(launch_request(conversation_id=11, turn_id=3))

    finish_turn1_drain.set()
    finish_turn2.set()
    await registry.shutdown()
    assert registry.active_count == 0

    with pytest.raises(ValueError, match="shutdown_timeout_seconds"):
        TaskRegistry(draining_runner, shutdown_timeout_seconds=0)
    with pytest.raises(ValueError, match="shutdown_timeout_seconds"):
        TaskRegistry(draining_runner, shutdown_timeout_seconds=float("inf"))

    stubborn_started = asyncio.Event()
    release_stubborn = asyncio.Event()
    stubborn_exited = asyncio.Event()

    class StubbornRunner(AgentRunner):
        def __init__(self) -> None:
            pass

        @override
        async def run(
            self,
            context: AgentExecutionContext,
            *,
            on_before_complete: Callable[[], None] | None = None,
        ) -> None:
            del context, on_before_complete
            stubborn_started.set()
            try:
                while not release_stubborn.is_set():
                    try:
                        await release_stubborn.wait()
                    except asyncio.CancelledError:
                        continue
            finally:
                stubborn_exited.set()

    bounded_registry = TaskRegistry(StubbornRunner(), shutdown_timeout_seconds=0.05)
    warning_logged = asyncio.Event()
    logger = logging.getLogger("backend.app.services.task_registry")
    handler = EventLogHandler(warning_logged)
    logger.addHandler(handler)
    try:
        bounded_registry.start(launch_request(conversation_id=99, turn_id=1))
        await stubborn_started.wait()
        await asyncio.wait_for(bounded_registry.shutdown(), timeout=1.0)
        # Timed-out live tasks retain strong references until they actually terminate.
        assert bounded_registry.active_count == 1
        assert warning_logged.is_set()
        assert any(
            getattr(record, "remaining_count", None) == 1
            for record in handler.records
        )
    finally:
        logger.removeHandler(handler)
        release_stubborn.set()
        await asyncio.wait_for(stubborn_exited.wait(), timeout=1.0)
    await asyncio.sleep(0)
    assert bounded_registry.active_count == 0
