"""Typed HTTP dependency wiring for Session identity and application services."""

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
    OutboundAgentEvent,
    OutboundStreamEvent,
)
from backend.app.api.security import (
    mark_clear_session_cookie,
    read_session_token,
    verify_csrf_header,
)
from backend.app.auth import BaseTokenCodec
from backend.app.auth.models import AuthServiceUnavailable, SessionTokenInvalid
from backend.app.common.config import Settings
from backend.app.common.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    Message,
    RecordStatus,
    UserRecord,
    session_scope,
)
from backend.app.schemas import AgentEventType
from backend.app.services.authentication import (
    AuthenticatedSession,
    AuthenticationRequired,
    AuthenticationService,
)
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
CurrentSessionDependency = Callable[[Request], Awaitable[AuthenticatedSession | int]]


class BaseCurrentUserProvider(ABC):
    """Replaceable runtime Session identity boundary."""

    @abstractmethod
    async def get_authenticated_session(self, request: Request) -> AuthenticatedSession:
        """Return the authenticated normal user and opaque Session context."""


class SessionCurrentUserProvider(BaseCurrentUserProvider):
    """Resolve the current user from the server-side authentication Session."""

    def __init__(
        self,
        authentication_service: AuthenticationService,
        token_codec: BaseTokenCodec,
    ) -> None:
        self._authentication_service = authentication_service
        self._token_codec = token_codec

    async def get_authenticated_session(self, request: Request) -> AuthenticatedSession:
        cached = getattr(request.state, "authenticated_session", None)
        if isinstance(cached, AuthenticatedSession):
            return cached
        try:
            token = read_session_token(request, token_codec=self._token_codec)
            if token is None:
                raise AuthenticationRequired
            authenticated = await self._authentication_service.authenticate_active(token)
        except (AuthenticationRequired, SessionTokenInvalid) as error:
            mark_clear_session_cookie(request)
            raise AppError(
                code="auth_required",
                message="Authentication is required.",
                http_status=HTTPStatus.UNAUTHORIZED,
            ) from error
        except AuthServiceUnavailable as error:
            raise AppError(
                code="auth_service_unavailable",
                message="Authentication is temporarily unavailable.",
                http_status=HTTPStatus.SERVICE_UNAVAILABLE,
            ) from error
        request.state.authenticated_session = authenticated
        return authenticated


def configure_http_api(
    app: FastAPI,
    *,
    session_factory: AsyncSessionFactory,
    redis: Redis,
    launcher: BaseAgentLoopLauncher,
    authentication_service: AuthenticationService,
    token_codec: BaseTokenCodec,
) -> None:
    """Install runtime dependencies without performing external I/O."""
    app.state.session_factory = session_factory
    app.state.redis = redis
    app.state.agent_loop_launcher = launcher
    app.state.authentication_service = authentication_service
    app.state.auth_token_codec = token_codec
    app.state.current_user_provider = SessionCurrentUserProvider(
        authentication_service,
        token_codec,
    )


async def get_authenticated_session(request: Request) -> AuthenticatedSession:
    provider = cast(BaseCurrentUserProvider, request.app.state.current_user_provider)
    return await provider.get_authenticated_session(request)


async def get_current_user(request: Request) -> UserRecord:
    return (await get_authenticated_session(request)).user


async def get_current_user_id(request: Request) -> int:
    """Reuse the configured identity boundary for SSE authorization."""
    return (await get_current_user(request)).id


async def require_authenticated_write(request: Request) -> None:
    authenticated = await get_authenticated_session(request)
    codec = cast(BaseTokenCodec, request.app.state.auth_token_codec)
    verify_csrf_header(
        request,
        token=authenticated.token,
        token_codec=codec,
    )


def get_authentication_service(request: Request) -> AuthenticationService:
    return cast(AuthenticationService, request.app.state.authentication_service)


def get_token_codec(request: Request) -> BaseTokenCodec:
    return cast(BaseTokenCodec, request.app.state.auth_token_codec)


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
        max_active_loops_per_user=settings.agent.loop.max_active_loops_per_user,
        max_message_length=settings.agent.messages.max_message_length,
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
        return f"chatcmpl_agent_{uuid4().hex}"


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
        not isinstance(value, OutboundAgentEvent)
        or value.data.type is not AgentEventType.LOOP_STARTED
    ):
        raise RuntimeError("The first Agent event must be agent.loop.started")
    return int(value.data.conversation_id)


def _validate_bound_conversation(
    event: OutboundStreamEvent,
    conversation_id: int,
) -> None:
    value = event.root
    if isinstance(value, OutboundAgentEvent) and int(value.data.conversation_id) != conversation_id:
        raise RuntimeError("An Agent task cannot write another conversation stream")
