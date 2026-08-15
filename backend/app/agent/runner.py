"""Agent Loop orchestration and the sole outbound EventSink writer."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal, override

from backend.app.agent.context import ContextBuildError, build_context
from backend.app.agent.contracts import (
    BaseAgentEventSink,
    BaseChatModelAdapter,
    BaseCompletionIdFactory,
    BaseMessagePersistence,
    BaseToolExecutor,
    BaseToolRegistry,
)
from backend.app.agent.factory import AgentFactory
from backend.app.agent.middleware.limits import AgentLimitError, LimitMiddleware
from backend.app.agent.middleware.message_persistence import (
    AgentPersistenceError,
    MessagePersistenceMiddleware,
    ModelCompletionTracker,
)
from backend.app.agent.middleware.tool_execution import (
    ToolExecutionMiddleware,
    ToolExecutionStateError,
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
)
from langchain.agents.middleware.types import InputAgentState
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
)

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
        event_sink: BaseAgentEventSink,
        completion_id_factory: BaseCompletionIdFactory,
        clock: BaseClock,
        agent_factory: AgentFactory,
        system_prompt: str,
        context_message_limit: int,
        max_model_calls: int,
        max_tool_calls: int,
    ) -> None:
        if context_message_limit < 1:
            raise ValueError("context_message_limit must be positive")
        self._provider_adapter = provider_adapter
        self._provider_config = provider_config
        self._persistence = persistence
        self._tool_registry = tool_registry
        self._tool_executor = tool_executor
        self._event_sink = event_sink
        self._completion_id_factory = completion_id_factory
        self._clock = clock
        self._agent_factory = agent_factory
        self._system_prompt = system_prompt
        self._context_message_limit = context_message_limit
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls

    async def run(self, context: AgentExecutionContext) -> None:
        """Execute one already-claimed Agent Loop through its terminal state."""
        outbound = _OutboundWriter(self._event_sink)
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
            )
            graph = self._agent_factory.build(
                model=model,
                tools=tools,
                system_prompt=self._system_prompt,
                middleware=(limits, persistence, tool_execution),
            )
            completion_window: _CompletionWindow | None = None
            async for raw_item in graph.astream(
                _agent_input(initial_messages),
                stream_mode=_STREAM_MODES,
                version=_STREAM_VERSION,
            ):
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
                    if message.chunk_position == "last":
                        if message.id is None:
                            raise AgentPersistenceError(
                                "agent_model_message_id_missing",
                                "The model response did not include a message identifier.",
                            )
                        completion_tracker.finish(message.id)
                        completion_window = None
                        continue
                    chunk = _to_openai_chunk(
                        message,
                        completion_window,
                        model=self._provider_config.model,
                    )
                    if chunk is not None:
                        await outbound.append(
                            OutboundStreamEvent(
                                root=OutboundChatCompletion(data=chunk)
                            )
                        )
                elif mode == "custom":
                    internal = InternalAgentEvent.model_validate(payload)
                    await outbound.append(
                        self._to_outbound_internal(context, internal)
                    )
                elif mode != "updates":
                    raise AgentPersistenceError(
                        "agent_stream_mode_invalid",
                        "The Agent runtime returned an unknown stream mode.",
                    )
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
            await outbound.append(
                self._agent_event(
                    context,
                    AgentEventType.LOOP_COMPLETED,
                    LoopCompletedData(
                        final_message_id=str(persistence.final_message_id)
                    ),
                )
            )
            await outbound.append(
                OutboundStreamEvent(root=OutboundDone())
            )
        except asyncio.CancelledError:
            await self._repair_cancelled(context)
            raise
        except Exception as exc:
            code, safe_message = _map_fatal_error(exc)
            try:
                await self._persistence.fail_and_repair(
                    context,
                    code,
                    safe_message,
                )
            except Exception as repair_exc:
                raise AgentRunnerFatalError(
                    "The Agent fatal boundary could not repair persistence."
                ) from repair_exc
            await outbound.append(
                self._agent_event(
                    context,
                    AgentEventType.LOOP_FAILED,
                    LoopFailedData(code=code, message=safe_message),
                )
            )

    async def _repair_cancelled(self, context: AgentExecutionContext) -> None:
        try:
            await self._persistence.fail_and_repair(
                context,
                "agent_cancelled",
                "The Agent Loop was cancelled during application shutdown.",
            )
        except Exception as exc:
            raise AgentRunnerFatalError(
                "The cancelled Agent Loop could not repair persistence."
            ) from exc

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
            elif persisted.role is MessageRole.TOOL:
                message_kind = "tool"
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
                    message=_public_message(persisted),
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
                    tool_call_id=value.invocation.tool_call_id,
                    message_id=str(value.message.id),
                ),
            )
        if isinstance(value, InternalToolFailed):
            if value.result.error_code is None:
                raise AgentPersistenceError(
                    "agent_tool_error_code_missing",
                    "A failed Tool result omitted its stable error code.",
                )
            return self._agent_event(
                context,
                AgentEventType.TOOL_FAILED,
                ToolFailedData(
                    tool_call_id=value.invocation.tool_call_id,
                    message_id=str(value.message.id),
                    code=value.result.error_code,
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
    ) -> OutboundStreamEvent:
        return OutboundStreamEvent(
            root=OutboundAgentEvent(
                data=AgentEventEnvelope(
                    conversation_id=str(context.conversation_id),
                    request_message_id=str(context.request_message_id),
                    type=event_type,
                    created_at=self._clock.now(),
                    data=data,
                )
            )
        )


class _OutboundWriter:
    """One-way degraded EventSink behavior frozen by P02."""

    def __init__(self, sink: BaseAgentEventSink) -> None:
        self._sink = sink
        self.degraded = False

    async def append(self, event: OutboundStreamEvent) -> None:
        if self.degraded:
            return
        try:
            await self._sink.append(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.degraded = True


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
        if not isinstance(index, int):
            raise AgentPersistenceError(
                "agent_tool_call_index_missing",
                "The model returned a Tool Call without an array index.",
            )
        name = call.get("name")
        arguments = call.get("args")
        tool_calls.append(
            ChunkToolCall(
                index=index,
                id=call.get("id"),
                type=(
                    ToolCallType.FUNCTION
                    if call.get("id") is not None
                    else None
                ),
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


def _public_message(message: PersistedMessage) -> PublicMessage:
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
    if message.request_message_id is None:
        raise AgentPersistenceError(
            "agent_persisted_message_invalid",
            "An Agent message omitted its request identifier.",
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
        conversation_id=str(message.conversation_id),
        sequence_no=str(message.sequence_no),
        request_message_id=str(message.request_message_id),
        role=public_role,
        content=message.content,
        tool_calls=tool_calls,
        tool_call_id=message.tool_call_id,
    )


def _map_fatal_error(exc: Exception) -> tuple[str, str]:
    if isinstance(
        exc,
        (
            AgentLimitError,
            AgentPersistenceError,
            ToolExecutionStateError,
        ),
    ):
        return exc.code, exc.safe_message
    if isinstance(exc, (ContextBuildError, ProviderConfigurationError)):
        return exc.code, str(exc)
    if isinstance(exc, ToolBatchError):
        return exc.code.value, "The Agent could not coordinate Tool execution."
    return "agent_execution_failed", "The Agent Loop could not complete."
