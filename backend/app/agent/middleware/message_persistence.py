"""Complete assistant persistence at LangChain model boundaries."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING, override

from backend.app.agent.contracts import BaseChatModelAdapter, BaseMessagePersistence
from backend.app.agent.models import (
    AgentExecutionContext,
    InternalAgentEvent,
    InternalMessagePersisted,
    PersistedMessage,
    PersistedToolCall,
    ProviderState,
    ToolCallFunction,
    ToolExecutionResult,
    ToolInvocation,
)
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateAssistantMessage,
    CreateToolMessage,
    MessageRecord,
    MessageRepository,
    UserRepository,
    session_scope,
)
from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage
from langgraph.config import get_stream_writer
from langgraph.runtime import Runtime
from pydantic import JsonValue, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from backend.app.agent.middleware.tool_execution import ToolExecutionMiddleware

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class AgentPersistenceError(RuntimeError):
    """Stable fatal error for invalid state or unavailable persistence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


class ModelCompletionTracker:
    """Associate one public Completion ID with a complete LangChain message."""

    def __init__(self) -> None:
        self._active_completion_id: str | None = None
        self._by_message_id: dict[str, str] = {}

    @property
    def active_completion_id(self) -> str | None:
        return self._active_completion_id

    def start(self, completion_id: str) -> None:
        if self._active_completion_id is not None:
            raise AgentPersistenceError(
                "agent_completion_overlap",
                "The agent produced overlapping model calls.",
            )
        self._active_completion_id = completion_id

    def finish(self, message_id: str) -> str:
        completion_id = self._active_completion_id
        if completion_id is None:
            raise AgentPersistenceError(
                "agent_completion_missing",
                "The agent model completion could not be identified.",
            )
        existing = self._by_message_id.get(message_id)
        if existing is not None and existing != completion_id:
            raise AgentPersistenceError(
                "agent_completion_duplicate",
                "The agent reused a completed model message identifier.",
            )
        self._by_message_id[message_id] = completion_id
        self._active_completion_id = None
        return completion_id

    def observe(self, message_id: str) -> None:
        """Associate a model-window chunk ID without closing that window."""
        completion_id = self._active_completion_id
        if completion_id is None:
            raise AgentPersistenceError(
                "agent_completion_missing",
                "The agent model completion could not be identified.",
            )
        existing = self._by_message_id.get(message_id)
        if existing is not None and existing != completion_id:
            raise AgentPersistenceError(
                "agent_completion_duplicate",
                "The agent reused a model message identifier.",
            )
        self._by_message_id[message_id] = completion_id

    def get(self, message_id: str | None) -> str:
        if message_id is None:
            raise AgentPersistenceError(
                "agent_model_message_id_missing",
                "The model response did not include a message identifier.",
            )
        try:
            return self._by_message_id[message_id]
        except KeyError as exc:
            raise AgentPersistenceError(
                "agent_completion_unmatched",
                "The complete model response could not be matched to its stream.",
            ) from exc


class RepositoryMessagePersistence(BaseMessagePersistence):
    """Implement the frozen persistence boundary with real repositories."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        adapter: BaseChatModelAdapter,
    ) -> None:
        self._session_factory = session_factory
        self._adapter = adapter

    @override
    async def load_context(
        self,
        context: AgentExecutionContext,
    ) -> Sequence[PersistedMessage]:
        async with session_scope(self._session_factory) as session:
            messages = MessageRepository(session)
            request = await messages.get_request_user_message(
                context.user_id,
                context.conversation_id,
                context.request_message_id,
            )
            if request is None:
                raise AgentPersistenceError(
                    "agent_request_message_missing",
                    "The Agent Loop request message no longer exists.",
                )
            records: list[MessageRecord] = []
            cursor: int | None = None
            while True:
                page = await messages.list_normal_for_conversation(
                    context.user_id,
                    context.conversation_id,
                    sequence_cursor=cursor,
                    limit=1_000,
                )
                records.extend(page)
                if len(page) < 1_000:
                    break
                cursor = page[-1].sequence_no
            return tuple(_to_persisted(record) for record in records)

    @override
    async def persist_assistant(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
    ) -> PersistedMessage:
        command = self._assistant_command(context, message, completion_id)
        async with session_scope(self._session_factory) as session:
            conversations, messages = await _lock_loop(session, context)
            record = await messages.create_assistant(
                context.user_id,
                context.conversation_id,
                command.model_copy(
                    update={
                        "sequence_no": await messages.next_sequence_no_while_conversation_locked(
                            context.user_id,
                            context.conversation_id,
                        )
                    }
                ),
            )
            del conversations
            return _to_persisted(record)

    @override
    async def persist_tool_result(
        self,
        invocation: ToolInvocation,
        result: ToolExecutionResult,
    ) -> PersistedMessage:
        context = invocation.context
        async with session_scope(self._session_factory) as session:
            _, messages = await _lock_loop(session, context)
            sequence_no = await messages.next_sequence_no_while_conversation_locked(
                context.user_id,
                context.conversation_id,
            )
            record = await messages.create_tool(
                context.user_id,
                context.conversation_id,
                CreateToolMessage(
                    sequence_no=sequence_no,
                    request_message_id=context.request_message_id,
                    tool_call_id=invocation.tool_call_id,
                    content=result.content,
                    metadata=(
                        {"tool_error_code": result.error_code}
                        if result.error_code is not None
                        else {}
                    ),
                ),
            )
            return _to_persisted(record)

    @override
    async def persist_final_and_complete(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
    ) -> PersistedMessage:
        command = self._assistant_command(context, message, completion_id)
        async with session_scope(self._session_factory) as session:
            conversations, messages = await _lock_loop(session, context)
            record = await messages.create_assistant(
                context.user_id,
                context.conversation_id,
                command.model_copy(
                    update={
                        "sequence_no": await messages.next_sequence_no_while_conversation_locked(
                            context.user_id,
                            context.conversation_id,
                        )
                    }
                ),
            )
            updated = await conversations.mark_idle(
                context.user_id,
                context.conversation_id,
            )
            if updated is None:
                raise AgentPersistenceError(
                    "agent_conversation_missing",
                    "The Agent Loop conversation no longer exists.",
                )
            return _to_persisted(record)

    @override
    async def fail_and_repair(
        self,
        context: AgentExecutionContext,
        code: str,
        message: str,
    ) -> None:
        async with session_scope(self._session_factory) as session:
            conversations, messages = await _lock_loop(session, context)
            unmatched = await messages.find_unmatched_tool_calls(
                context.user_id,
                context.conversation_id,
                request_message_id=context.request_message_id,
            )
            for call in unmatched:
                sequence_no = await messages.next_sequence_no_while_conversation_locked(
                    context.user_id,
                    context.conversation_id,
                )
                await messages.create_tool(
                    context.user_id,
                    context.conversation_id,
                    CreateToolMessage(
                        sequence_no=sequence_no,
                        request_message_id=call.request_message_id,
                        tool_call_id=call.tool_call.id,
                        content=json.dumps(
                            {
                                "error": {
                                    "code": (
                                        "server_restarted"
                                        if code == "server_restarted"
                                        else "tool_not_executed"
                                    ),
                                    "message": (
                                        "The server restarted before the tool completed."
                                        if code == "server_restarted"
                                        else "The Agent Loop ended before the tool completed."
                                    ),
                                }
                            },
                            separators=(",", ":"),
                            sort_keys=True,
                        ),
                    ),
                )
            updated = await conversations.mark_failed(
                context.user_id,
                context.conversation_id,
                error_code=code,
                error_message=message,
            )
            if updated is None:
                raise AgentPersistenceError(
                    "agent_conversation_missing",
                    "The Agent Loop conversation no longer exists.",
                )

    def _assistant_command(
        self,
        context: AgentExecutionContext,
        message: AIMessage,
        completion_id: str,
    ) -> CreateAssistantMessage:
        content = _assistant_content(message)
        tool_calls = _persisted_tool_calls(message)
        provider_state: ProviderState | None = self._adapter.extract_provider_state(message)
        return CreateAssistantMessage(
            sequence_no=1,
            request_message_id=context.request_message_id,
            content=content,
            tool_calls=tool_calls or None,
            provider_state=provider_state,
            metadata={"completion_id": completion_id},
        )


class MessagePersistenceMiddleware(AgentMiddleware[AgentState[None], None]):
    """Persist each complete AIMessage before the graph can continue."""

    def __init__(
        self,
        persistence: BaseMessagePersistence,
        context: AgentExecutionContext,
        completion_tracker: ModelCompletionTracker,
        tool_execution: ToolExecutionMiddleware,
    ) -> None:
        self._persistence = persistence
        self._context = context
        self._completion_tracker = completion_tracker
        self._tool_execution = tool_execution
        self.final_message_id: int | None = None

    @override
    async def aafter_model(
        self,
        state: AgentState[None],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        del runtime
        message = state["messages"][-1]
        if not isinstance(message, AIMessage):
            raise AgentPersistenceError(
                "agent_invalid_model_response",
                "The model returned an invalid assistant message.",
            )
        completion_id = self._completion_tracker.get(message.id)
        if message.tool_calls:
            persisted = await self._persistence.persist_assistant(
                self._context,
                message,
                completion_id,
            )
            self._tool_execution.register_batch(message)
        else:
            persisted = await self._persistence.persist_final_and_complete(
                self._context,
                message,
                completion_id,
            )
            self.final_message_id = persisted.id
        _write_internal_event(
            InternalAgentEvent(
                root=InternalMessagePersisted(
                    message=persisted,
                    completion_id=completion_id,
                )
            )
        )
        return None


async def _lock_loop(
    session: AsyncSession,
    context: AgentExecutionContext,
) -> tuple[ConversationRepository, MessageRepository]:
    users = UserRepository(session)
    conversations = ConversationRepository(session)
    messages = MessageRepository(session)
    if await users.lock_normal_by_id(context.user_id) is None:
        raise AgentPersistenceError(
            "agent_user_missing",
            "The Agent Loop user no longer exists.",
        )
    conversation = await conversations.lock_normal_for_user(
        context.user_id,
        context.conversation_id,
    )
    if conversation is None:
        raise AgentPersistenceError(
            "agent_conversation_missing",
            "The Agent Loop conversation no longer exists.",
        )
    request = await messages.get_request_user_message(
        context.user_id,
        context.conversation_id,
        context.request_message_id,
    )
    if request is None:
        raise AgentPersistenceError(
            "agent_request_message_missing",
            "The Agent Loop request message no longer exists.",
        )
    return conversations, messages


def _assistant_content(message: AIMessage) -> str | None:
    if isinstance(message.content, str):
        return message.content or None
    raise AgentPersistenceError(
        "agent_unsupported_message_content",
        "The model returned unsupported assistant content.",
    )


def _persisted_tool_calls(message: AIMessage) -> tuple[PersistedToolCall, ...]:
    calls: list[PersistedToolCall] = []
    for call in message.tool_calls:
        tool_call_id = call["id"]
        if tool_call_id is None:
            raise AgentPersistenceError(
                "agent_tool_call_id_missing",
                "The model returned a Tool Call without an identifier.",
            )
        try:
            arguments = _JSON_OBJECT.validate_python(call["args"])
        except ValidationError as exc:
            raise AgentPersistenceError(
                "agent_invalid_tool_arguments",
                "The model returned invalid tool arguments.",
            ) from exc
        calls.append(
            PersistedToolCall(
                id=tool_call_id,
                function=ToolCallFunction(
                    name=call["name"],
                    arguments=json.dumps(
                        arguments,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                ),
            )
        )
    return tuple(calls)


def _to_persisted(record: MessageRecord) -> PersistedMessage:
    return PersistedMessage(
        id=record.id,
        user_id=record.user_id,
        conversation_id=record.conversation_id,
        sequence_no=record.sequence_no,
        role=record.role,
        content=record.content,
        tool_calls=record.tool_calls,
        tool_call_id=record.tool_call_id,
        request_message_id=record.request_message_id,
        provider_state=record.provider_state,
    )


def _write_internal_event(event: InternalAgentEvent) -> None:
    get_stream_writer()(event.model_dump(mode="json"))
