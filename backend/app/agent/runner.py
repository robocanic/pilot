"""Agent Loop orchestration and the sole outbound EventSink writer."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Callable, Mapping
from datetime import UTC, datetime
from typing import Literal, override

from backend.app.agent.context import ContextBuildError, build_context
from backend.app.agent.contracts import (
    BaseAgentEventSink,
    BaseAgentEventSinkFactory,
    BaseChatModelAdapter,
    BaseCompletionIdFactory,
    BaseMessagePersistence,
    BaseToolExecutor,
    BaseToolRegistry,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.middleware._common import AgentFatalError
from backend.app.agent.middleware.limits import LimitMiddleware
from backend.app.agent.middleware.message_persistence import (
    AgentPersistenceError,
    MessagePersistenceMiddleware,
    ModelCompletionTracker,
)
from backend.app.agent.middleware.tool_execution import (
    ToolExecutionMiddleware,
)
from backend.app.agent.models import (
    AgentExecutionContext,
    InternalAgentEvent,
    InternalMessagePersisted,
    InternalToolCompleted,
    InternalToolFailed,
    InternalToolStarted,
    MessageRole,
    OutboundAgentEvent,
    OutboundChatCompletion,
    OutboundDone,
    OutboundStreamEvent,
    PersistedMessage,
    ProviderConfig,
)
from backend.app.agent.providers.base import ProviderConfigurationError
from backend.app.agent.tools.base import ToolBatchError
from backend.app.agent.tools.parallel import ParallelToolCoordinator
from backend.app.schemas import (
    AgentEventEnvelope,
    AgentEventType,
    ChatCompletionChoice,
    ChatCompletionDelta,
    ChunkToolCall,
    ChunkToolFunction,
    FinishReason,
    LoopCompletedData,
    LoopFailedData,
    LoopStartedData,
    MessagePersistedData,
    OpenAIChatCompletionChunk,
    PublicMessage,
    PublicToolCall,
    PublicToolCallFunction,
    ToolCallType,
    ToolCompletedData,
    ToolFailedData,
    ToolStartedData,
    TurnUsageResponse,
)
from langchain.agents.middleware.types import InputAgentState
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
)

_LOGGER = logging.getLogger(__name__)
_STREAM_MODES: tuple[Literal["messages", "updates", "custom"], ...] = (
    "messages",
    "updates",
    "custom",
)
_STREAM_VERSION: Literal["v2"] = "v2"


class BaseClock(ABC):
    """Injectable wall-clock boundary for deterministic public events."""

    @abstractmethod
    def now(self) -> datetime:
        """Return a timezone-aware instant."""


class SystemClock(BaseClock):
    """Production UTC clock."""

    @override
    def now(self) -> datetime:
        return datetime.now(UTC)


class AgentRunnerFatalError(RuntimeError):
    """The fatal boundary itself failed to repair PostgreSQL state."""


class AgentRunner:
    """Run one standard LangChain Agent graph and serialize all outbound events."""

    def __init__(
        self,
        *,
        provider_adapter: BaseChatModelAdapter,
        provider_config: ProviderConfig,
        persistence: BaseMessagePersistence,
        tool_registry: BaseToolRegistry,
        tool_executor: BaseToolExecutor,
        event_sink_factory: BaseAgentEventSinkFactory,
        completion_id_factory: BaseCompletionIdFactory,
        clock: BaseClock,
        agent_factory: AgentFactory,
        system_prompt: str,
        context_message_limit: int,
        max_model_calls: int,
        max_tool_calls: int,
        cancel_repair_timeout_seconds: float = 5.0,
        lease_owner: str | None = None,
        lease_ttl_seconds: float = 60.0,
        lease_heartbeat_interval_seconds: float = 20.0,
    ) -> None:
        if context_message_limit < 1:
            raise ValueError("context_message_limit must be positive")
        if (
            not math.isfinite(cancel_repair_timeout_seconds)
            or cancel_repair_timeout_seconds <= 0
        ):
            raise ValueError("cancel_repair_timeout_seconds must be positive")
        if not math.isfinite(lease_ttl_seconds) or lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")
        if (
            not math.isfinite(lease_heartbeat_interval_seconds)
            or lease_heartbeat_interval_seconds <= 0
        ):
            raise ValueError("lease_heartbeat_interval_seconds must be positive")
        self._provider_adapter = provider_adapter
        self._provider_config = provider_config
        self._persistence = persistence
        self._tool_registry = tool_registry
        self._tool_executor = tool_executor
        self._event_sink_factory = event_sink_factory
        self._completion_id_factory = completion_id_factory
        self._clock = clock
        self._agent_factory = agent_factory
        self._system_prompt = system_prompt
        self._context_message_limit = context_message_limit
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._cancel_repair_timeout_seconds = cancel_repair_timeout_seconds
        self._lease_owner = lease_owner
        self._lease_ttl_seconds = lease_ttl_seconds
        self._lease_heartbeat_interval_seconds = lease_heartbeat_interval_seconds

    async def run(
        self,
        context: AgentExecutionContext,
        *,
        on_before_complete: Callable[[], None] | None = None,
    ) -> None:
        """Execute one already-claimed Agent Loop through its terminal state."""
        outbound = _OutboundWriter(
            self._event_sink_factory.for_context(context),
            context=context,
        )
        first_token_at: datetime | None = None
        completed_events_emitted = False
        lease_lost = False
        heartbeat_task: asyncio.Task[None] | None = None
        if self._lease_owner is not None:
            runner_task = asyncio.current_task()
            assert runner_task is not None

            async def _lease_heartbeat() -> None:
                nonlocal lease_lost
                assert self._lease_owner is not None
                while True:
                    await asyncio.sleep(self._lease_heartbeat_interval_seconds)
                    try:
                        renewed = await self._persistence.renew_lease(
                            context,
                            lease_owner=self._lease_owner,
                            lease_ttl_seconds=self._lease_ttl_seconds,
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        _LOGGER.warning(
                            "Agent turn lease renewal failed "
                            "(conversation_id=%s, turn_id=%s, exception_type=%s)",
                            context.conversation_id,
                            context.turn_id,
                            type(exc).__name__,
                            extra={
                                "conversation_id": context.conversation_id,
                                "turn_id": context.turn_id,
                                "request_message_id": context.request_message_id,
                                "exception_type": type(exc).__name__,
                            },
                        )
                        continue
                    if not renewed:
                        lease_lost = True
                        runner_task.cancel()
                        return

            heartbeat_task = asyncio.create_task(
                _lease_heartbeat(),
                name=f"turn-lease-heartbeat-{context.turn_id}",
            )

        async def _stop_heartbeat() -> None:
            if heartbeat_task is None:
                return
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task

        try:
            await outbound.append(self._loop_started(context))
            persisted_context = await self._persistence.load_context(context)
            initial_messages = build_context(
                persisted_context,
                adapter=self._provider_adapter,
                message_limit=self._context_message_limit,
            )
            model = self._provider_adapter.create_model(self._provider_config)
            tools = self._tool_registry.snapshot(context)
            completion_tracker = ModelCompletionTracker()
            tool_execution = ToolExecutionMiddleware(
                context=context,
                executor=self._tool_executor,
                persistence=self._persistence,
                coordinator=ParallelToolCoordinator(),
            )
            limits = LimitMiddleware(
                max_model_calls=self._max_model_calls,
                max_tool_calls=self._max_tool_calls,
            )
            persistence = MessagePersistenceMiddleware(
                self._persistence,
                context,
                completion_tracker,
                tool_execution,
                first_token_at_getter=lambda: first_token_at,
            )
            # LangChain's create_agent runs awrap_model_call outer-to-inner and
            # aafter_model inner-to-outer. Placing persistence before limits
            # ensures LimitMiddleware.aafter_model runs BEFORE
            # MessagePersistenceMiddleware.aafter_model so over-limit tool
            # calls are rejected before any DB write, while
            # LimitMiddleware.awrap_model_call still guards every model call.
            graph = self._agent_factory.build(
                model=model,
                tools=tools,
                system_prompt=self._system_prompt,
                middleware=(persistence, limits, tool_execution),
            )
            completion_window: _CompletionWindow | None = None
            tool_calls_count = 0
            stream = graph.astream(
                _agent_input(initial_messages),
                stream_mode=_STREAM_MODES,
                version=_STREAM_VERSION,
            )
            try:
                async for raw_item in stream:
                    mode, payload = _parse_stream_item(raw_item)
                    if mode == "messages":
                        message, metadata = _parse_message_payload(payload)
                        if (
                            not isinstance(message, AIMessageChunk)
                            or metadata.get("langgraph_node") != "model"
                        ):
                            continue
                        if completion_window is None:
                            completion_window = _CompletionWindow(
                                completion_id=self._completion_id_factory.create(),
                                created=int(self._clock.now().timestamp()),
                            )
                            completion_tracker.start(completion_window.completion_id)
                        if message.id is not None:
                            completion_tracker.observe(message.id)
                        chunk = _to_openai_chunk(
                            message,
                            completion_window,
                            model=self._provider_config.model,
                        )
                        if chunk is not None:
                            if first_token_at is None and (
                                chunk.choices[0].delta.content is not None
                                or chunk.choices[0].delta.tool_calls is not None
                            ):
                                first_token_at = self._clock.now()
                            await outbound.append(
                                OutboundStreamEvent(
                                    root=OutboundChatCompletion(data=chunk)
                                )
                            )
                        if message.chunk_position == "last":
                            if message.id is None:
                                raise AgentPersistenceError(
                                    "agent_model_message_id_missing",
                                    "The model response did not include a message identifier.",
                                )
                            completion_tracker.finish(message.id)
                            completion_window = None
                    elif mode == "custom":
                        internal = InternalAgentEvent.model_validate(payload)
                        if (
                            isinstance(internal.root, InternalMessagePersisted)
                            and internal.root.message.role is MessageRole.TOOL
                        ):
                            tool_calls_count += 1
                        await outbound.append(
                            self._to_outbound_internal(context, internal)
                        )
                    elif mode != "updates":
                        raise AgentPersistenceError(
                            "agent_stream_mode_invalid",
                            "The Agent runtime returned an unknown stream mode.",
                        )
            finally:
                if isinstance(stream, AsyncGenerator):
                    await stream.aclose()
            if completion_window is not None:
                raise AgentPersistenceError(
                    "agent_completion_incomplete",
                    "The Agent model stream ended before its complete message.",
                )
            if persistence.final_message_id is None:
                raise AgentPersistenceError(
                    "agent_final_message_missing",
                    "The Agent Loop ended without a final assistant message.",
                )
            completed_usage = (
                TurnUsageResponse.from_domain(persistence.cumulative_usage)
                if persistence.cumulative_usage is not None
                else None
            )
            finished_at = self._clock.now()
            await outbound.append(
                self._agent_event(
                    context,
                    AgentEventType.LOOP_COMPLETED,
                    LoopCompletedData(
                        final_message_id=str(persistence.final_message_id),
                        usage=completed_usage,
                        model_calls=persistence.model_calls,
                        tool_calls=tool_calls_count,
                        first_token_at=first_token_at,
                        finished_at=finished_at,
                    ),
                    created_at=finished_at,
                )
            )
            await outbound.append(
                OutboundStreamEvent(root=OutboundDone())
            )
            completed_events_emitted = True
            if on_before_complete is not None:
                on_before_complete()
            await self._persistence.complete_turn(
                context,
                final_message_id=persistence.final_message_id,
                first_token_at=first_token_at,
                finished_at=finished_at,
            )
        except asyncio.CancelledError:
            await _stop_heartbeat()
            if on_before_complete is not None:
                on_before_complete()
            if lease_lost:
                _LOGGER.warning(
                    "Agent loop aborted because turn lease was lost "
                    "(conversation_id=%s, turn_id=%s, request_message_id=%s)",
                    context.conversation_id,
                    context.turn_id,
                    context.request_message_id,
                    extra={
                        "conversation_id": context.conversation_id,
                        "turn_id": context.turn_id,
                        "request_message_id": context.request_message_id,
                    },
                )
                return
            await self._repair_cancelled(context, first_token_at=first_token_at)
            raise
        except Exception as exc:
            await _stop_heartbeat()
            code, safe_message = _map_fatal_error(exc)
            _LOGGER.error(
                "Agent loop failed "
                "(conversation_id=%s, turn_id=%s, request_message_id=%s, "
                "error_code=%s, exception_type=%s)",
                context.conversation_id,
                context.turn_id,
                context.request_message_id,
                code,
                type(exc).__name__,
                extra={
                    "conversation_id": context.conversation_id,
                    "turn_id": context.turn_id,
                    "request_message_id": context.request_message_id,
                    "error_code": code,
                    "exception_type": type(exc).__name__,
                },
            )
            if on_before_complete is not None:
                on_before_complete()
            try:
                terminal_summary = await self._persistence.fail_and_repair(
                    context,
                    code,
                    safe_message,
                    first_token_at=first_token_at,
                )
            except Exception as repair_exc:
                _LOGGER.error(
                    "Agent loop fatal persistence repair failed "
                    "(conversation_id=%s, turn_id=%s, request_message_id=%s, "
                    "error_code=%s, exception_type=%s)",
                    context.conversation_id,
                    context.turn_id,
                    context.request_message_id,
                    code,
                    type(repair_exc).__name__,
                    extra={
                        "conversation_id": context.conversation_id,
                        "turn_id": context.turn_id,
                        "request_message_id": context.request_message_id,
                        "error_code": code,
                        "exception_type": type(repair_exc).__name__,
                    },
                )
                raise AgentRunnerFatalError(
                    "The Agent fatal boundary could not repair persistence."
                ) from repair_exc
            if completed_events_emitted:
                return
            if terminal_summary is not None:
                failed_usage = (
                    TurnUsageResponse.from_domain(terminal_summary.usage)
                    if terminal_summary.usage is not None
                    else None
                )
                failed_model_calls = terminal_summary.model_calls
                failed_tool_calls = terminal_summary.tool_calls
                failed_first_token_at = terminal_summary.first_token_at
                failed_finished_at = terminal_summary.finished_at
            else:
                failed_usage = None
                failed_model_calls = 0
                failed_tool_calls = 0
                failed_first_token_at = first_token_at
                failed_finished_at = self._clock.now()
            await outbound.append(
                self._agent_event(
                    context,
                    AgentEventType.LOOP_FAILED,
                    LoopFailedData(
                        code=code,
                        message=safe_message,
                        usage=failed_usage,
                        model_calls=failed_model_calls,
                        tool_calls=failed_tool_calls,
                        first_token_at=failed_first_token_at,
                        finished_at=failed_finished_at,
                    ),
                    created_at=failed_finished_at,
                )
            )
        finally:
            await _stop_heartbeat()

    async def _repair_cancelled(
        self,
        context: AgentExecutionContext,
        *,
        first_token_at: datetime | None,
    ) -> None:
        try:
            async with asyncio.timeout(self._cancel_repair_timeout_seconds):
                await self._persistence.fail_and_repair(
                    context,
                    "agent_cancelled",
                    "The Agent Loop was cancelled during application shutdown.",
                    first_token_at=first_token_at,
                )
        except TimeoutError as exc:
            _LOGGER.error(
                "Cancelled agent loop persistence repair timed out "
                "(conversation_id=%s, turn_id=%s, request_message_id=%s, exception_type=%s)",
                context.conversation_id,
                context.turn_id,
                context.request_message_id,
                type(exc).__name__,
                extra={
                    "conversation_id": context.conversation_id,
                    "turn_id": context.turn_id,
                    "request_message_id": context.request_message_id,
                    "exception_type": type(exc).__name__,
                },
            )
        except Exception as exc:
            _LOGGER.error(
                "Cancelled agent loop persistence repair failed "
                "(conversation_id=%s, turn_id=%s, request_message_id=%s, exception_type=%s)",
                context.conversation_id,
                context.turn_id,
                context.request_message_id,
                type(exc).__name__,
                extra={
                    "conversation_id": context.conversation_id,
                    "turn_id": context.turn_id,
                    "request_message_id": context.request_message_id,
                    "exception_type": type(exc).__name__,
                },
            )

    def _loop_started(
        self,
        context: AgentExecutionContext,
    ) -> OutboundStreamEvent:
        return self._agent_event(
            context,
            AgentEventType.LOOP_STARTED,
            LoopStartedData(
                provider=self._provider_config.provider.value,
                model=self._provider_config.model,
            ),
        )

    def _to_outbound_internal(
        self,
        context: AgentExecutionContext,
        event: InternalAgentEvent,
    ) -> OutboundStreamEvent:
        value = event.root
        if isinstance(value, InternalMessagePersisted):
            persisted = value.message
            if persisted.role is MessageRole.ASSISTANT:
                message_kind: Literal["assistant", "tool"] = "assistant"
                usage = (
                    TurnUsageResponse.from_domain(value.usage)
                    if value.usage is not None
                    else None
                )
            elif persisted.role is MessageRole.TOOL:
                message_kind = "tool"
                usage = None
            else:
                raise AgentPersistenceError(
                    "agent_persisted_message_invalid",
                    "An internal persisted event contained a user message.",
                )
            return self._agent_event(
                context,
                AgentEventType.MESSAGE_PERSISTED,
                MessagePersistedData(
                    message_kind=message_kind,
                    completion_id=value.completion_id,
                    tool_call_id=persisted.tool_call_id,
                    usage=usage,
                    message=_public_message(
                        persisted,
                        fallback_created_at=self._clock.now(),
                    ),
                ),
            )
        if isinstance(value, InternalToolStarted):
            return self._agent_event(
                context,
                AgentEventType.TOOL_STARTED,
                ToolStartedData(
                    tool_call_id=value.invocation.tool_call_id,
                    name=value.invocation.name,
                ),
            )
        if isinstance(value, InternalToolCompleted):
            return self._agent_event(
                context,
                AgentEventType.TOOL_COMPLETED,
                ToolCompletedData(
                    tool_call_id=value.tool_call_id,
                    message_id=str(value.message_id),
                ),
            )
        if isinstance(value, InternalToolFailed):
            return self._agent_event(
                context,
                AgentEventType.TOOL_FAILED,
                ToolFailedData(
                    tool_call_id=value.tool_call_id,
                    message_id=str(value.message_id),
                    code=value.error_code,
                    message="The tool could not complete the request.",
                ),
            )
        raise AgentPersistenceError(
            "agent_internal_event_invalid",
            "The Agent runtime returned an unknown internal event.",
        )

    def _agent_event(
        self,
        context: AgentExecutionContext,
        event_type: AgentEventType,
        data: (
            LoopStartedData
            | MessagePersistedData
            | ToolStartedData
            | ToolCompletedData
            | ToolFailedData
            | LoopCompletedData
            | LoopFailedData
        ),
        *,
        created_at: datetime | None = None,
    ) -> OutboundStreamEvent:
        return OutboundStreamEvent(
            root=OutboundAgentEvent(
                data=AgentEventEnvelope(
                    conversation_id=str(context.conversation_id),
                    turn_id=str(context.turn_id),
                    type=event_type,
                    created_at=created_at if created_at is not None else self._clock.now(),
                    data=data,
                )
            )
        )


class _OutboundWriter:
    """One-way degraded EventSink behavior frozen by P02."""

    def __init__(
        self,
        sink: BaseAgentEventSink,
        *,
        context: AgentExecutionContext,
    ) -> None:
        self._sink = sink
        self._context = context
        self.degraded = False

    async def append(self, event: OutboundStreamEvent) -> None:
        if self.degraded:
            return
        try:
            await self._sink.append(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.degraded = True
            _LOGGER.warning(
                "Agent event sink degraded "
                "(conversation_id=%s, turn_id=%s, request_message_id=%s, exception_type=%s)",
                self._context.conversation_id,
                self._context.turn_id,
                self._context.request_message_id,
                type(exc).__name__,
                extra={
                    "conversation_id": self._context.conversation_id,
                    "turn_id": self._context.turn_id,
                    "request_message_id": self._context.request_message_id,
                    "exception_type": type(exc).__name__,
                },
            )


class _CompletionWindow:
    def __init__(self, *, completion_id: str, created: int) -> None:
        self.completion_id = completion_id
        self.created = created
        self.role_emitted = False


def _agent_input(messages: object) -> InputAgentState:
    if not isinstance(messages, (tuple, list)):
        raise AgentPersistenceError(
            "agent_context_invalid",
            "The Agent context has an invalid message collection.",
        )
    normalized = InputAgentState(messages=[])
    for message in messages:
        if not isinstance(message, (AIMessage, HumanMessage, ToolMessage)):
            raise AgentPersistenceError(
                "agent_context_invalid",
                "The Agent context contains an unsupported message.",
            )
        normalized["messages"].append(message)
    return normalized


def _parse_stream_item(item: object) -> tuple[str, object]:
    if not isinstance(item, Mapping):
        raise AgentPersistenceError(
            "agent_stream_item_invalid",
            "The Agent runtime returned an invalid stream item.",
        )
    mode = item.get("type")
    if not isinstance(mode, str) or "data" not in item:
        raise AgentPersistenceError(
            "agent_stream_item_invalid",
            "The Agent runtime returned an invalid stream item.",
        )
    return mode, item["data"]


def _parse_message_payload(payload: object) -> tuple[object, Mapping[object, object]]:
    if not isinstance(payload, tuple) or len(payload) != 2:
        raise AgentPersistenceError(
            "agent_message_stream_invalid",
            "The Agent runtime returned an invalid message stream payload.",
        )
    message, metadata = payload
    if not isinstance(metadata, Mapping):
        raise AgentPersistenceError(
            "agent_message_stream_invalid",
            "The Agent runtime returned invalid message metadata.",
        )
    return message, metadata


def _to_openai_chunk(
    message: AIMessageChunk,
    window: _CompletionWindow,
    *,
    model: str,
) -> OpenAIChatCompletionChunk | None:
    if not isinstance(message.content, str):
        raise AgentPersistenceError(
            "agent_unsupported_message_content",
            "The model returned unsupported assistant content.",
        )
    tool_calls: list[ChunkToolCall] = []
    for call in message.tool_call_chunks:
        index = call.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise AgentPersistenceError(
                "agent_tool_call_index_missing",
                "The model returned a Tool Call without an array index.",
            )
        raw_call_id = call.get("id")
        call_id = raw_call_id if isinstance(raw_call_id, str) and raw_call_id else None
        name = call.get("name")
        arguments = call.get("args")
        tool_calls.append(
            ChunkToolCall(
                index=index,
                id=call_id,
                type=ToolCallType.FUNCTION if call_id is not None else None,
                function=ChunkToolFunction(
                    name=name if isinstance(name, str) and name else None,
                    arguments=(
                        arguments
                        if isinstance(arguments, str) and arguments
                        else None
                    ),
                ),
            )
        )
    raw_finish_reason = message.response_metadata.get("finish_reason")
    finish_reason: FinishReason | None = None
    if raw_finish_reason is not None:
        if not isinstance(raw_finish_reason, str):
            raise AgentPersistenceError(
                "agent_finish_reason_invalid",
                "The model returned an invalid finish reason.",
            )
        try:
            finish_reason = FinishReason(raw_finish_reason)
        except ValueError as exc:
            raise AgentPersistenceError(
                "agent_finish_reason_unsupported",
                "The model returned an unsupported finish reason.",
            ) from exc
    role: Literal["assistant"] | None = (
        "assistant" if not window.role_emitted else None
    )
    has_delta = bool(message.content) or bool(tool_calls) or finish_reason is not None
    if not has_delta:
        return None
    window.role_emitted = True
    return OpenAIChatCompletionChunk(
        id=window.completion_id,
        created=window.created,
        model=model,
        choices=(
            ChatCompletionChoice(
                delta=ChatCompletionDelta(
                    role=role,
                    content=message.content or None,
                    tool_calls=tuple(tool_calls) or None,
                ),
                finish_reason=finish_reason,
            ),
        ),
    )


def _public_message(
    message: PersistedMessage,
    *,
    fallback_created_at: datetime,
) -> PublicMessage:
    tool_calls = (
        tuple(
            PublicToolCall(
                id=call.id,
                function=PublicToolCallFunction(
                    name=call.function.name,
                    arguments=call.function.arguments,
                ),
            )
            for call in message.tool_calls
        )
        if message.tool_calls is not None
        else None
    )
    if message.turn_id is None:
        raise AgentPersistenceError(
            "agent_persisted_message_invalid",
            "An Agent message omitted its turn identifier.",
        )
    if message.role is MessageRole.ASSISTANT:
        public_role: Literal["assistant", "tool"] = "assistant"
    elif message.role is MessageRole.TOOL:
        public_role = "tool"
    else:
        raise AgentPersistenceError(
            "agent_persisted_message_invalid",
            "An Agent event cannot expose a user message.",
        )
    return PublicMessage(
        id=str(message.id),
        turn_id=str(message.turn_id),
        sequence_no=str(message.sequence_no),
        role=public_role,
        content=message.content,
        tool_calls=tool_calls,
        tool_call_id=message.tool_call_id,
        created_at=(
            message.created_at
            if message.created_at is not None
            else fallback_created_at
        ),
    )


def _map_fatal_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, AgentFatalError):
        return exc.code, exc.safe_message
    if isinstance(exc, (ContextBuildError, ProviderConfigurationError)):
        return exc.code, str(exc)
    if isinstance(exc, ToolBatchError):
        return exc.code.value, "The Agent could not coordinate Tool execution."
    return "agent_execution_failed", "The Agent Loop could not complete."
