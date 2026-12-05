"""Typed HTTP dependency wiring for Session identity and application services."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Annotated, cast, override
from uuid import uuid4

from backend.app.agent import (
    AgentExecutionContext,
    BaseAgentEventSink,
    BaseAgentEventSinkFactory,
    BaseAgentLoopLauncher,
    BaseCompletionIdFactory,
    BaseConversationStreamAccess,
    TurnStreamState,
)
from backend.app.api.errors import auth_service_unavailable
from backend.app.api.security import (
    get_settings,
    mark_clear_session_cookie,
    read_session_token,
    verify_csrf_header,
)
from backend.app.auth import BaseTokenCodec
from backend.app.auth.models import AuthServiceUnavailable, SessionTokenInvalid
from backend.app.common.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    TurnRepository,
    UserRecord,
    read_only_scope,
)
from backend.app.schemas.common import EntityId
from backend.app.services.authentication import (
    AuthenticatedSession,
    AuthenticationRequired,
    AuthenticationService,
)
from backend.app.services.conversations import ConversationService
from backend.app.services.message_submission import MessageSubmissionService
from backend.app.services.streaming import RedisAgentEventSink
from fastapi import FastAPI, Path, Request
from redis.asyncio import Redis

CurrentSessionDependency = Callable[[Request], Awaitable[AuthenticatedSession]]
ConversationIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=19),
]
TurnIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=19),
]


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
            raise auth_service_unavailable() from error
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
    settings = get_settings(request)
    worker_id = getattr(request.app.state, "worker_id", None)
    return MessageSubmissionService(
        factory,
        launcher,
        max_active_loops_per_user=settings.agent.loop.max_active_loops_per_user,
        max_message_length=settings.agent.messages.max_message_length,
        provider_name=settings.llm.provider.value,
        model_name=settings.llm.model,
        lease_owner=worker_id if isinstance(worker_id, str) else None,
        lease_ttl_seconds=(
            settings.agent.loop.lease_ttl_seconds
            if isinstance(worker_id, str)
            else None
        ),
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
    async def get_turn_stream_state(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        async with read_only_scope(self._session_factory) as session:
            return await TurnRepository(session).get_turn_stream_state(
                user_id,
                conversation_id,
                turn_id,
            )


class UUIDCompletionIdFactory(BaseCompletionIdFactory):
    """Create opaque public IDs that never reuse Provider or Message IDs."""

    @override
    def create(self) -> str:
        return f"chatcmpl_agent_{uuid4().hex}"


class RedisAgentEventSinkFactory(BaseAgentEventSinkFactory):
    """Create one turn-scoped Redis event sink per Agent execution context."""

    def __init__(
        self,
        redis: Redis,
        *,
        event_ttl_seconds: int,
        stream_maxlen: int,
    ) -> None:
        if event_ttl_seconds <= 0:
            raise ValueError("event_ttl_seconds must be positive")
        if stream_maxlen <= 0:
            raise ValueError("stream_maxlen must be positive")
        self._redis = redis
        self._event_ttl_seconds = event_ttl_seconds
        self._stream_maxlen = stream_maxlen

    @override
    def for_context(
        self,
        context: AgentExecutionContext,
    ) -> BaseAgentEventSink:
        return RedisAgentEventSink(
            self._redis,
            conversation_id=context.conversation_id,
            turn_id=context.turn_id,
            event_ttl_seconds=self._event_ttl_seconds,
            stream_maxlen=self._stream_maxlen,
        )
