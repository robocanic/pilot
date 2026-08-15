"""FastAPI application assembly with no import-time external I/O."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

from backend.app.agent import (
    BaseChatModelAdapter,
    BaseCompletionIdFactory,
    BaseToolExecutor,
    BaseToolRegistry,
    ProviderConfig,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.middleware import RepositoryMessagePersistence
from backend.app.agent.providers import create_provider_registry
from backend.app.agent.runner import AgentRunner, BaseClock, SystemClock
from backend.app.agent.tools import ToolRegistry
from backend.app.api import (
    RepositoryConversationStreamAccess,
    TaskScopedRedisAgentEventSink,
    UUIDCompletionIdFactory,
    build_api_router,
    configure_http_api,
    get_authenticated_session,
)
from backend.app.api.v1 import build_events_router
from backend.app.auth import (
    BasePasswordHasher,
    BoundedArgon2PasswordHasher,
    EmailNormalizer,
    PasswordPolicy,
)
from backend.app.auth.sessions import HmacTokenCodec, RedisSessionStore
from backend.app.common.config import Settings
from backend.app.common.logging import configure_logging, shutdown_logging
from backend.app.db import create_engine, create_session_factory
from backend.app.services import (
    ConversationStreamingService,
    LoopRecoveryService,
    TaskRegistry,
)
from backend.app.services.authentication import AuthenticationService
from backend.app.web import configure_spa
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

_PHASE1_SYSTEM_PROMPT = "You are a helpful assistant."


class AgentRuntimeComponents:
    """Explicit replaceable runtime components for production and controlled tests."""

    def __init__(
        self,
        *,
        provider_adapter: BaseChatModelAdapter,
        tool_registry: BaseToolRegistry,
        tool_executor: BaseToolExecutor,
        completion_id_factory: BaseCompletionIdFactory,
        clock: BaseClock,
        agent_factory: AgentFactory,
    ) -> None:
        self.provider_adapter = provider_adapter
        self.tool_registry = tool_registry
        self.tool_executor = tool_executor
        self.completion_id_factory = completion_id_factory
        self.clock = clock
        self.agent_factory = agent_factory


class _ApplicationResources:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        redis: Redis,
        task_registry: TaskRegistry,
        recovery: LoopRecoveryService,
        password_hasher: BasePasswordHasher,
    ) -> None:
        self.engine = engine
        self.redis = redis
        self.task_registry = task_registry
        self.recovery = recovery
        self.password_hasher = password_hasher


@asynccontextmanager
async def application_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Repair stale loops before readiness and close resources in dependency order."""
    resources = cast(_ApplicationResources, app.state.resources)
    try:
        app.state.ready = False
        await resources.recovery.recover_all_users()
        app.state.ready = True
        yield
    finally:
        app.state.ready = False
        await resources.task_registry.shutdown()
        await resources.password_hasher.aclose()
        await resources.redis.aclose()
        await resources.engine.dispose()
        shutdown_logging(app.state.logging_listener)


def create_app(
    settings: Settings | None = None,
    *,
    agent_runtime: AgentRuntimeComponents | None = None,
) -> FastAPI:
    """Create a fully wired app without opening external connections."""
    resolved_settings = settings or Settings.load()
    logging_listener = configure_logging(resolved_settings.logging)
    engine = create_engine(resolved_settings.database)
    session_factory = create_session_factory(engine)
    redis = Redis.from_url(str(resolved_settings.redis.url), decode_responses=True)
    token_codec = HmacTokenCodec(resolved_settings.auth)
    password_hasher = BoundedArgon2PasswordHasher(
        resolved_settings.auth,
        PasswordPolicy(),
    )
    authentication_service = AuthenticationService(
        session_factory,
        EmailNormalizer(),
        password_hasher,
        RedisSessionStore(redis, resolved_settings.auth, token_codec),
        token_codec,
    )
    runtime = agent_runtime or _build_default_agent_runtime(resolved_settings)
    provider_config = _provider_config(resolved_settings)
    persistence = RepositoryMessagePersistence(
        session_factory,
        runtime.provider_adapter,
    )
    event_sink = TaskScopedRedisAgentEventSink(
        redis,
        event_ttl_seconds=resolved_settings.sse.event_ttl_seconds,
        stream_maxlen=resolved_settings.sse.stream_maxlen,
    )
    runner = AgentRunner(
        provider_adapter=runtime.provider_adapter,
        provider_config=provider_config,
        persistence=persistence,
        tool_registry=runtime.tool_registry,
        tool_executor=runtime.tool_executor,
        event_sink=event_sink,
        completion_id_factory=runtime.completion_id_factory,
        clock=runtime.clock,
        agent_factory=runtime.agent_factory,
        system_prompt=_PHASE1_SYSTEM_PROMPT,
        context_message_limit=resolved_settings.agent.context_message_limit,
        max_model_calls=resolved_settings.agent.max_model_calls_per_loop,
        max_tool_calls=resolved_settings.agent.max_tool_calls_per_loop,
    )
    task_registry = TaskRegistry(runner)
    recovery = LoopRecoveryService(session_factory, persistence)
    app = FastAPI(
        title="Pilot",
        debug=resolved_settings.application.debug,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        swagger_ui_oauth2_redirect_url="/api/docs/oauth2-redirect",
        redoc_url=None,
        lifespan=application_lifespan,
    )
    app.state.settings = resolved_settings
    app.state.logging_listener = logging_listener
    app.state.ready = False
    app.state.resources = _ApplicationResources(
        engine=engine,
        redis=redis,
        task_registry=task_registry,
        recovery=recovery,
        password_hasher=password_hasher,
    )
    configure_http_api(
        app,
        session_factory=session_factory,
        redis=redis,
        launcher=task_registry,
        authentication_service=authentication_service,
        token_codec=token_codec,
    )
    streaming_service = ConversationStreamingService(
        redis,
        RepositoryConversationStreamAccess(session_factory),
        heartbeat_seconds=resolved_settings.sse.heartbeat_seconds,
        event_ttl_seconds=resolved_settings.sse.event_ttl_seconds,
    )
    events_router = build_events_router(
        streaming_service,
        current_session_dependency=get_authenticated_session,
        route_prefix="",
    )
    app.include_router(build_api_router(events_router=events_router))
    configure_spa(
        app,
        distribution_directory=resolved_settings.application.spa_dist_dir,
    )
    return app


def _build_default_agent_runtime(settings: Settings) -> AgentRuntimeComponents:
    registry = create_provider_registry()
    provider_adapter = registry.resolve(
        settings.llm.provider.value,
        settings.llm.compatibility_profile.value,
    )
    tools = ToolRegistry(
        default_timeout_seconds=settings.tool.timeout_seconds,
        default_max_output_bytes=settings.tool.max_output_bytes,
    )
    return AgentRuntimeComponents(
        provider_adapter=provider_adapter,
        tool_registry=tools,
        tool_executor=tools.executor,
        completion_id_factory=UUIDCompletionIdFactory(),
        clock=SystemClock(),
        agent_factory=AgentFactory(),
    )


def _provider_config(settings: Settings) -> ProviderConfig:
    return ProviderConfig(
        provider=settings.llm.provider,
        compatibility_profile=settings.llm.compatibility_profile,
        model=settings.llm.model,
        base_url=settings.llm.base_url,
        api_key=settings.llm.api_key,
        request_timeout_seconds=settings.llm.request_timeout_seconds,
        max_retries=settings.llm.max_retries,
    )
