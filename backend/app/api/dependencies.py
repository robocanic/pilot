"""Typed HTTP dependency wiring for identity and P04 services."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import cast, override
from uuid import uuid4

from backend.app.agent import (
    AgentStatus,
    BaseAgentEventSink,
    BaseAgentLoopLauncher,
    BaseCompletionIdFactory,
    BaseConversationStreamAccess,
    ConversationStreamState,
    MessageRole,
    OutboundHarnessEvent,
    OutboundStreamEvent,
)
from backend.app.core.config import Settings
from backend.app.core.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    Message,
    RecordStatus,
    UserRecord,
    UserRepository,
    session_scope,
)
from backend.app.schemas import HarnessEventType
from backend.app.services.conversations import ConversationService
from backend.app.services.message_submission import MessageSubmissionService
from backend.app.services.streaming import (
    ConversationEventStore,
    RedisAgentEventSink,
)
from fastapi import FastAPI, Request
from redis.asyncio import Redis
from sqlalchemy import select

CurrentUserIdDependency = Callable[[Request], Awaitable[int]]


class BaseCurrentUserProvider(ABC):
    """Replaceable runtime identity boundary."""

    @abstractmethod
    async def get_current_user(self) -> UserRecord:
        """Return the authenticated normal user or fail closed."""


class DevelopmentCurrentUserProvider(BaseCurrentUserProvider):
    """Load the configured development identity from PostgreSQL."""

    def __init__(self, session_factory: AsyncSessionFactory, *, user_id: int) -> None:
        if user_id <= 0:
            raise ValueError("development user_id must be positive")
        self._session_factory = session_factory
        self._user_id = user_id

    async def get_current_user(self) -> UserRecord:
        async with session_scope(self._session_factory) as session:
            user = await UserRepository(session).get_normal_by_id(self._user_id)
            if user is None:
                raise AppError(
                    code="current_user_unavailable",
                    message="The configured development user is unavailable.",
                    http_status=HTTPStatus.SERVICE_UNAVAILABLE,
                )
            return user


def configure_http_api(
    app: FastAPI,
    *,
    session_factory: AsyncSessionFactory,
    redis: Redis,
    launcher: BaseAgentLoopLauncher,
) -> None:
    """Install P04 runtime dependencies without performing external I/O."""
    settings = cast(Settings, app.state.settings)
    user_id = settings.application.dev_user_id
    if not settings.application.dev_auth_enabled or user_id is None:
        raise RuntimeError("Phase 1 has no non-development identity provider")
    app.state.session_factory = session_factory
    app.state.redis = redis
    app.state.agent_loop_launcher = launcher
    app.state.current_user_provider = DevelopmentCurrentUserProvider(
        session_factory,
        user_id=user_id,
    )


async def get_current_user(request: Request) -> UserRecord:
    provider = cast(BaseCurrentUserProvider, request.app.state.current_user_provider)
    return await provider.get_current_user()


async def get_current_user_id(request: Request) -> int:
    """Reuse the configured identity boundary for SSE authorization."""
    return (await get_current_user(request)).id


def get_conversation_service(request: Request) -> ConversationService:
    factory = cast(AsyncSessionFactory, request.app.state.session_factory)
    return ConversationService(factory)


def get_message_submission_service(request: Request) -> MessageSubmissionService:
    factory = cast(AsyncSessionFactory, request.app.state.session_factory)
    launcher = cast(BaseAgentLoopLauncher, request.app.state.agent_loop_launcher)
    settings = cast(Settings, request.app.state.settings)
    return MessageSubmissionService(
        factory,
        launcher,
        max_active_loops_per_user=settings.agent.max_active_loops_per_user,
        max_message_length=settings.agent.max_message_length,
    )


def get_session_factory(request: Request) -> AsyncSessionFactory:
    return cast(AsyncSessionFactory, request.app.state.session_factory)


def get_redis(request: Request) -> Redis:
    return cast(Redis, request.app.state.redis)


class RepositoryConversationStreamAccess(BaseConversationStreamAccess):
    """Read the minimal tenant-scoped PostgreSQL state required by SSE."""

    def __init__(self, session_factory: AsyncSessionFactory) -> None:
        self._session_factory = session_factory

    @override
    async def get_stream_state(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationStreamState | None:
        async with session_scope(self._session_factory) as session:
            conversation = await ConversationRepository(session).get_normal_for_user(
                user_id,
                conversation_id,
            )
            if conversation is None:
                return None
            request_message_id = await session.scalar(
                select(Message.id)
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                    Message.role == MessageRole.USER,
                    Message.status == RecordStatus.NORMAL,
                )
                .order_by(Message.sequence_no.desc())
                .limit(1)
            )
            return ConversationStreamState(
                user_id=user_id,
                conversation_id=conversation_id,
                request_message_id=request_message_id,
                agent_status=AgentStatus(conversation.agent_status),
            )


class UUIDCompletionIdFactory(BaseCompletionIdFactory):
    """Create opaque public IDs that never reuse Provider or Message IDs."""

    @override
    def create(self) -> str:
        return f"chatcmpl_harness_{uuid4().hex}"


class TaskScopedRedisAgentEventSink(BaseAgentEventSink):
    """Route each Agent task to exactly one conversation-scoped Redis sink."""

    def __init__(
        self,
        redis: Redis,
        *,
        event_ttl_seconds: int,
        stream_maxlen: int,
    ) -> None:
        self._redis = redis
        self._event_ttl_seconds = event_ttl_seconds
        self._stream_maxlen = stream_maxlen
        self._bindings: dict[asyncio.Task[object], _TaskSinkBinding] = {}

    @override
    async def append(self, event: OutboundStreamEvent) -> str:
        task = cast(asyncio.Task[object] | None, asyncio.current_task())
        if task is None:
            raise RuntimeError("Agent events require an owning asyncio Task")
        binding = self._bindings.get(task)
        if binding is None:
            conversation_id = _started_conversation_id(event)
            await ConversationEventStore(
                self._redis,
                conversation_id=conversation_id,
                event_ttl_seconds=self._event_ttl_seconds,
            ).clear()
            binding = _TaskSinkBinding(
                conversation_id=conversation_id,
                sink=RedisAgentEventSink(
                    self._redis,
                    conversation_id=conversation_id,
                    event_ttl_seconds=self._event_ttl_seconds,
                    stream_maxlen=self._stream_maxlen,
                ),
            )
            self._bindings[task] = binding
            task.add_done_callback(self._release_task)
        _validate_bound_conversation(event, binding.conversation_id)
        return await binding.sink.append(event)

    def _release_task(self, task: asyncio.Task[object]) -> None:
        self._bindings.pop(task, None)


class _TaskSinkBinding:
    def __init__(
        self,
        *,
        conversation_id: int,
        sink: RedisAgentEventSink,
    ) -> None:
        self.conversation_id = conversation_id
        self.sink = sink


def _started_conversation_id(event: OutboundStreamEvent) -> int:
    value = event.root
    if (
        not isinstance(value, OutboundHarnessEvent)
        or value.data.type is not HarnessEventType.LOOP_STARTED
    ):
        raise RuntimeError("The first Agent event must be harness.loop.started")
    return int(value.data.conversation_id)


def _validate_bound_conversation(
    event: OutboundStreamEvent,
    conversation_id: int,
) -> None:
    value = event.root
    if (
        isinstance(value, OutboundHarnessEvent)
        and int(value.data.conversation_id) != conversation_id
    ):
        raise RuntimeError("An Agent task cannot write another conversation stream")
