"""Runnable, test-only Phase 1 app with deterministic model barriers."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast, override
from uuid import uuid4

from backend.app.agent import (
    AgentExecutionContext,
    PersistedToolCall,
    ToolCallFunction,
    TurnUsage,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.runner import SystemClock
from backend.app.agent.tools import ToolDefinition, ToolOutput, ToolRegistry
from backend.app.api import UUIDCompletionIdFactory
from backend.app.common.config import (
    AgentLoopSettings,
    AgentMessageSettings,
    AgentSettings,
    AgentToolSettings,
    AppEnvironment,
    ApplicationSettings,
    ApplicationWebSettings,
    AuthCookieSettings,
    AuthSecretsSettings,
    AuthSettings,
    DatabaseSettings,
    EventRedisStreamSettings,
    EventSettings,
    EventSSESettings,
    LLMConnectionSettings,
    LLMSettings,
    LogColor,
    LoggingFileSettings,
    LoggingSettings,
    LogLevel,
    LogOutput,
    RedisSettings,
    Settings,
    ToolDefaultsSettings,
)
from backend.app.common.provider import CompatibilityProfile, ProviderName
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateTurn,
    CreateUserMessage,
    MessageRepository,
    TurnRepository,
    session_scope,
)
from backend.app.db.models import User
from backend.app.main import AgentRuntimeComponents, create_app
from backend.tests.fakes.llm import (
    FakeChatModelAdapter,
    ScriptedFailure,
    ScriptedStep,
    ScriptedStreamingChatModel,
    ScriptedTextResponse,
    ScriptedToolCall,
    ScriptedToolResponse,
    ScriptedUsage,
)
from backend.tests.fakes.tools import FakeToolArguments
from fastapi import APIRouter, FastAPI, Response, status
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    PostgresDsn,
    PrivateAttr,
    RedisDsn,
    SecretStr,
)
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

_DEFAULT_DATABASE_URL = "postgresql+asyncpg://pilot:pilot@127.0.0.1:5432/pilot_test"
_DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/13"


class E2EScenarioState:
    """Observable test state; never registered by the production app factory."""

    def __init__(self) -> None:
        self.final_chunk_paused = asyncio.Event()
        self.release_final_chunk = asyncio.Event()
        self.tool_completed = asyncio.Event()
        self.tool_call_count = 0
        self.model: BarrierStreamingChatModel | None = None

    def reset(self) -> None:
        self.final_chunk_paused.clear()
        self.release_final_chunk.clear()
        self.tool_completed.clear()
        self.tool_call_count = 0
        if self.model is not None:
            self.model.reset_state()


class BarrierStreamingChatModel(ScriptedStreamingChatModel):
    """Deterministic prompt-routed E2E chat model with optional chunk barriers."""

    _scenario: E2EScenarioState = PrivateAttr()
    _paused_message_ids: set[str] = PrivateAttr(default_factory=set)

    def __init__(
        self,
        *,
        script: tuple[ScriptedStep, ...],
        scenario: E2EScenarioState,
    ) -> None:
        super().__init__(script=script)
        self._scenario = scenario
        self._paused_message_ids = set()

    def reset_state(self) -> None:
        self.call_count = 0
        self.observed_messages.clear()
        self._paused_message_ids.clear()

    @override
    def _next_step(
        self,
        messages: list[BaseMessage],
    ) -> ScriptedToolResponse | ScriptedTextResponse:
        self.observed_messages.append(tuple(messages))
        self.call_count += 1
        step = _select_e2e_step(
            messages,
            call_number=self.call_count,
            default_script=self.script,
        )
        if isinstance(step, ScriptedFailure):
            raise RuntimeError(step.message)
        if not isinstance(step, ScriptedToolResponse | ScriptedTextResponse):
            raise AssertionError("scripted E2E model received an invalid step")
        return step

    @override
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        async for chunk in super()._astream(
            messages,
            stop=stop,
            run_manager=run_manager,
            **kwargs,
        ):
            yield chunk
            message_id = chunk.message.id
            if (
                isinstance(message_id, str)
                and _should_pause_after_first_chunk(message_id)
                and message_id not in self._paused_message_ids
            ):
                self._paused_message_ids.add(message_id)
                self._scenario.final_chunk_paused.set()
                await self._scenario.release_final_chunk.wait()


def _latest_turn_context(messages: list[BaseMessage]) -> tuple[str, int]:
    latest_human_index = -1
    latest_prompt = ""
    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage):
            latest_human_index = index
            latest_prompt = (
                message.content if isinstance(message.content, str) else ""
            )
    if latest_human_index < 0:
        return ("", 0)
    tool_results_after_human = sum(
        1
        for message in messages[latest_human_index + 1 :]
        if isinstance(message, ToolMessage)
    )
    return (latest_prompt.strip(), tool_results_after_human)


def _select_e2e_step(
    messages: list[BaseMessage],
    *,
    call_number: int,
    default_script: tuple[ScriptedStep, ...],
) -> ScriptedStep:
    prompt, tool_results = _latest_turn_context(messages)
    if prompt == "trigger-failure":
        return ScriptedFailure(message="scripted e2e failure")
    if prompt == "no-usage":
        return ScriptedTextResponse(
            message_id=f"e2e-no-usage-{call_number}",
            chunks=("Reply without ", "usage metadata."),
            usage=None,
        )
    if prompt == "multi-step-usage":
        if tool_results == 0:
            return ScriptedToolResponse(
                message_id=f"e2e-multi-step-tool-{call_number}",
                calls=(
                    ScriptedToolCall(
                        id=f"call-e2e-multi-{call_number}",
                        name="echo",
                        argument_fragments=('{"value":', '"turn1"}'),
                    ),
                ),
                usage=ScriptedUsage(input_tokens=100, output_tokens=20),
            )
        return ScriptedTextResponse(
            message_id=f"e2e-multi-step-final-{call_number}",
            chunks=("Turn 1 complete: ", "step two done."),
            usage=ScriptedUsage(input_tokens=150, output_tokens=30),
        )
    if prompt == "turn-two-usage":
        return ScriptedTextResponse(
            message_id=f"e2e-turn-two-{call_number}",
            chunks=("Turn 2 ", "immediate reply."),
            usage=ScriptedUsage(input_tokens=80, output_tokens=40),
        )
    if prompt == "turn-after-failure":
        return ScriptedTextResponse(
            message_id=f"e2e-recovered-{call_number}",
            chunks=("Recovered ", "successfully."),
            usage=ScriptedUsage(input_tokens=45, output_tokens=15),
        )
    if not default_script:
        raise AssertionError("scripted E2E model requires a default script")
    if tool_results == 0:
        return default_script[0]
    return default_script[1] if len(default_script) > 1 else default_script[-1]


def _should_pause_after_first_chunk(message_id: str) -> bool:
    return message_id == "e2e-final-response" or message_id.startswith(
        "e2e-multi-step-final-"
    )


class E2EScenarioStatus(BaseModel):
    """Narrow response returned by the browser-test control route."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    final_chunk_paused: bool
    final_chunk_released: bool
    tool_completed: bool
    tool_call_count: int
    model_call_count: int


def create_e2e_app() -> FastAPI:
    """Build the production wiring with explicit no-network test dependencies."""
    settings = _settings()
    _require_test_database(str(settings.database.url))
    scenario = E2EScenarioState()
    registry = ToolRegistry(
        default_timeout_seconds=settings.agent.tools.defaults.timeout_seconds,
        default_max_output_bytes=settings.agent.tools.defaults.max_output_bytes,
    )
    registry.register(_scenario_tool(scenario))
    model = BarrierStreamingChatModel(
        script=(
            ScriptedToolResponse(
                message_id="e2e-tool-response",
                calls=(
                    ScriptedToolCall(
                        id="call-e2e-echo",
                        name="echo",
                        argument_fragments=('{"value":', '"browser"}'),
                    ),
                ),
                usage=ScriptedUsage(input_tokens=10, output_tokens=5),
            ),
            ScriptedTextResponse(
                message_id="e2e-final-response",
                chunks=("Final answer ", "after refresh."),
                usage=ScriptedUsage(input_tokens=15, output_tokens=8),
            ),
        ),
        scenario=scenario,
    )
    scenario.model = model
    runtime = AgentRuntimeComponents(
        provider_adapter=FakeChatModelAdapter(model),
        tool_registry=registry,
        tool_executor=registry.executor,
        completion_id_factory=UUIDCompletionIdFactory(),
        clock=SystemClock(),
        agent_factory=AgentFactory(),
    )
    application = create_app(settings, agent_runtime=runtime)
    application.state.e2e_scenario = scenario
    _install_test_lifespan(application, scenario)
    _install_control_routes(application, scenario)
    return application


def _scenario_tool(scenario: E2EScenarioState) -> ToolDefinition:
    async def execute(
        arguments: BaseModel,
        context: AgentExecutionContext,
    ) -> ToolOutput:
        del context
        parsed = FakeToolArguments.model_validate(arguments)
        scenario.tool_call_count += 1
        scenario.tool_completed.set()
        return ToolOutput(root={"echo": f"{parsed.value}-{'x' * 2_048}"})

    return ToolDefinition(
        name="echo",
        description="Return the supplied deterministic browser-test value.",
        args_schema=FakeToolArguments,
        handler=execute,
    )


def _install_test_lifespan(
    application: FastAPI,
    scenario: E2EScenarioState,
) -> None:
    production_lifespan = application.router.lifespan_context

    @asynccontextmanager
    async def e2e_lifespan(active_app: FastAPI) -> AsyncIterator[None]:
        scenario.reset()
        await _reset_test_data(active_app)
        async with production_lifespan(active_app):
            yield

    application.router.lifespan_context = e2e_lifespan


async def _reset_test_data(application: FastAPI) -> None:
    session_factory = cast(
        AsyncSessionFactory,
        application.state.session_factory,
    )
    async with session_scope(session_factory) as session:
        await session.execute(
            text(
                "TRUNCATE TABLE turns, messages, conversations, users "
                "RESTART IDENTITY CASCADE"
            )
        )
    redis = cast(Redis, application.state.redis)
    await redis.flushdb()


class E2ESeededConversation(BaseModel):
    """Response from the test-only multi-turn conversation seeder."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str
    turn_count: int


def _install_control_routes(
    application: FastAPI,
    scenario: E2EScenarioState,
) -> None:
    router = APIRouter(prefix="/_test/e2e", tags=["test-only"])

    @router.get("/status", response_model=E2EScenarioStatus)
    async def get_status() -> E2EScenarioStatus:
        model = scenario.model
        return E2EScenarioStatus(
            final_chunk_paused=scenario.final_chunk_paused.is_set(),
            final_chunk_released=scenario.release_final_chunk.is_set(),
            tool_completed=scenario.tool_completed.is_set(),
            tool_call_count=scenario.tool_call_count,
            model_call_count=0 if model is None else model.call_count,
        )

    @router.post("/release", response_model=E2EScenarioStatus)
    async def release_final_chunk() -> E2EScenarioStatus:
        scenario.release_final_chunk.set()
        return await get_status()

    @router.post("/reset", response_model=E2EScenarioStatus)
    async def reset_scenario() -> E2EScenarioStatus:
        scenario.release_final_chunk.set()
        scenario.reset()
        await _reset_test_data(application)
        return await get_status()

    @router.post("/revoke-sessions", status_code=status.HTTP_204_NO_CONTENT)
    async def revoke_sessions() -> Response:
        settings = cast(Settings, application.state.settings)
        redis = cast(Redis, application.state.redis)
        keys = [
            key
            async for key in redis.scan_iter(match=f"{settings.auth.session.namespace}*")
        ]
        if keys:
            await redis.delete(*keys)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post("/seed-long-conversation", response_model=E2ESeededConversation)
    async def seed_long_conversation(turn_count: int = 25) -> E2ESeededConversation:
        session_factory = cast(
            AsyncSessionFactory,
            application.state.session_factory,
        )
        async with session_scope(session_factory) as session:
            user = await session.scalar(select(User).order_by(User.id.desc()).limit(1))
            if user is None:
                raise RuntimeError("No registered user available for E2E seed.")
            conversations = ConversationRepository(session)
            messages = MessageRepository(session)
            turns = TurnRepository(session)
            conversation = await conversations.create_for_user(
                user.id,
                CreateConversation(title="Long Paginated Conversation"),
            )
            seq = 0
            parent_turn_id: int | None = None
            base_time = datetime(2026, 7, 25, 12, 0, 0, tzinfo=UTC)
            for turn_no in range(1, turn_count + 1):
                seq += 1
                user_msg = await messages.create_user(
                    user.id,
                    conversation.id,
                    CreateUserMessage(
                        sequence_no=seq,
                        content=f"Historical prompt #{turn_no}",
                        client_message_id=uuid4(),
                    ),
                )
                turn = await turns.create_running(
                    user.id,
                    conversation.id,
                    CreateTurn(
                        turn_no=turn_no,
                        parent_turn_id=parent_turn_id,
                        request_message_id=user_msg.id,
                        attempt_no=1,
                        is_active=True,
                        provider="openai_chat_completions",
                        model="e2e-fake-model",
                    ),
                )
                if turn_no == turn_count:
                    seq += 1
                    await messages.create_assistant(
                        user.id,
                        conversation.id,
                        CreateAssistantMessage(
                            sequence_no=seq,
                            request_message_id=user_msg.id,
                            turn_id=turn.id,
                            content=None,
                            tool_calls=(
                                PersistedToolCall(
                                    id=f"call-seed-{turn_no}",
                                    function=ToolCallFunction(
                                        name="echo",
                                        arguments='{"value":"seeded-tool"}',
                                    ),
                                ),
                            ),
                        ),
                    )
                    seq += 1
                    await messages.create_tool(
                        user.id,
                        conversation.id,
                        CreateToolMessage(
                            sequence_no=seq,
                            request_message_id=user_msg.id,
                            turn_id=turn.id,
                            tool_call_id=f"call-seed-{turn_no}",
                            content='{"echo":"seeded-tool-output"}',
                        ),
                    )
                    await turns.increment_tool_calls(user.id, conversation.id, turn.id)
                seq += 1
                final_msg = await messages.create_assistant(
                    user.id,
                    conversation.id,
                    CreateAssistantMessage(
                        sequence_no=seq,
                        request_message_id=user_msg.id,
                        turn_id=turn.id,
                        content=f"Historical reply #{turn_no}",
                    ),
                )
                await turns.record_model_step(
                    user.id,
                    conversation.id,
                    turn.id,
                    first_token_at=base_time,
                    step_usage=TurnUsage(
                        input_tokens=10 + turn_no,
                        output_tokens=5,
                        total_tokens=15 + turn_no,
                    ),
                )
                await turns.mark_completed(
                    user.id,
                    conversation.id,
                    turn.id,
                    final_message_id=final_msg.id,
                    first_token_at=base_time,
                    finished_at=base_time,
                )
                parent_turn_id = turn.id
        return E2ESeededConversation(
            conversation_id=str(conversation.id),
            turn_count=turn_count,
        )

    # The production app may already end with an SPA fallback. Test routes must
    # be matched before it, while remaining entirely absent from create_app().
    for route in reversed(router.routes):
        application.router.routes.insert(0, route)


def _require_test_database(url: str) -> None:
    database_name = make_url(url).database or ""
    if "test" not in database_name.lower():
        raise RuntimeError("PILOT_E2E_DATABASE_URL must name a dedicated test database")


def _settings() -> Settings:
    return Settings(
        application=ApplicationSettings(
            environment=AppEnvironment.TEST,
            debug=False,
            base_url=AnyHttpUrl(
                os.environ.get(
                    "PILOT_E2E_BASE_URL",
                    "http://127.0.0.1:8012",
                )
            ),
            web=ApplicationWebSettings(
                spa_dist_dir=Path(
                    os.environ.get(
                        "PILOT_E2E_SPA_DIST_DIR",
                        "backend/app/web/static",
                    )
                )
            ),
        ),
        database=DatabaseSettings(
            url=PostgresDsn(
                os.environ.get(
                    "PILOT_E2E_DATABASE_URL",
                    _DEFAULT_DATABASE_URL,
                )
            )
        ),
        redis=RedisSettings(
            url=RedisDsn(
                os.environ.get(
                    "PILOT_E2E_REDIS_URL",
                    _DEFAULT_REDIS_URL,
                )
            )
        ),
        auth=AuthSettings(
            secrets=AuthSecretsSettings(
                session_digest_secret=SecretStr(
                    "e2e-session-digest-secret-at-least-32-characters"
                ),
                csrf_derivation_secret=SecretStr(
                    "e2e-csrf-derivation-secret-at-least-32-characters"
                ),
            ),
            cookie=AuthCookieSettings(name="pilot_session", secure=False),
        ),
        logging=LoggingSettings(
            level=LogLevel.INFO,
            format="%(levelname)s %(message)s",
            date_format="%Y-%m-%d %H:%M:%S",
            outputs=frozenset({LogOutput.CONSOLE}),
            colors={
                LogLevel.DEBUG: LogColor.BRIGHT_BLACK,
                LogLevel.INFO: LogColor.GREEN,
                LogLevel.WARNING: LogColor.YELLOW,
                LogLevel.ERROR: LogColor.RED,
                LogLevel.CRITICAL: LogColor.BRIGHT_RED,
            },
            file=LoggingFileSettings(
                path=Path("logs/e2e.log"),
                max_bytes=1_048_576,
                backup_count=1,
            ),
        ),
        llm=LLMSettings(
            provider=ProviderName.OPENAI_CHAT_COMPLETIONS,
            compatibility_profile=CompatibilityProfile.CUSTOM,
            model="e2e-fake-model",
            connection=LLMConnectionSettings(
                base_url=AnyHttpUrl("https://example.invalid/v1"),
                api_key=SecretStr("e2e-test-placeholder"),
                request_timeout_seconds=10,
                max_retries=0,
            ),
        ),
        agent=AgentSettings(
            loop=AgentLoopSettings(
                max_active_loops_per_user=1,
                max_model_calls_per_loop=4,
                max_tool_calls_per_loop=2,
            ),
            messages=AgentMessageSettings(
                max_message_length=32_768,
                context_message_limit=200,
            ),
            tools=AgentToolSettings(
                defaults=ToolDefaultsSettings(
                    timeout_seconds=10,
                    max_output_bytes=1_048_576,
                )
            ),
        ),
        events=EventSettings(
            sse=EventSSESettings(heartbeat_seconds=1),
            redis_stream=EventRedisStreamSettings(
                ttl_seconds=3_600,
                maxlen=1_000,
            ),
        ),
    )
