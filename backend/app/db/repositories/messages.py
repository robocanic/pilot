"""Tenant-isolated complete Message persistence."""

from __future__ import annotations

from uuid import UUID

from backend.app.agent import MessageRole, PersistedToolCall
from backend.app.db.base import RecordStatus
from backend.app.db.entities import (
    CreateAssistantMessage,
    CreateToolMessage,
    CreateUserMessage,
    MessageRecord,
    UnmatchedToolCall,
)
from backend.app.db.models import Message
from backend.app.db.repositories.mappers import to_message_record
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession


class MessageRepository:
    """Ordered Message operations; callers own transaction and Conversation lock."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_normal_for_user(
        self,
        user_id: int,
        conversation_id: int,
        message_id: int,
    ) -> MessageRecord | None:
        model = await self._session.scalar(
            select(Message).where(
                Message.id == message_id,
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.status == RecordStatus.NORMAL,
            )
        )
        return to_message_record(model) if model is not None else None

    async def get_request_user_message(
        self,
        user_id: int,
        conversation_id: int,
        request_message_id: int,
    ) -> MessageRecord | None:
        """Support Service validation of the cross-row request-message invariant."""
        model = await self._session.scalar(
            select(Message).where(
                Message.id == request_message_id,
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.role == MessageRole.USER,
                Message.status == RecordStatus.NORMAL,
            )
        )
        return to_message_record(model) if model is not None else None

    async def find_user_by_client_message_id(
        self,
        user_id: int,
        conversation_id: int,
        client_message_id: UUID,
    ) -> MessageRecord | None:
        model = await self._session.scalar(
            select(Message).where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.client_message_id == client_message_id,
                Message.role == MessageRole.USER,
                Message.status == RecordStatus.NORMAL,
            )
        )
        return to_message_record(model) if model is not None else None

    async def list_normal_for_conversation(
        self,
        user_id: int,
        conversation_id: int,
        *,
        sequence_cursor: int | None,
        limit: int,
    ) -> tuple[MessageRecord, ...]:
        statement = select(Message).where(
            Message.user_id == user_id,
            Message.conversation_id == conversation_id,
            Message.status == RecordStatus.NORMAL,
        )
        if sequence_cursor is not None:
            statement = statement.where(Message.sequence_no > sequence_cursor)
        models = (
            await self._session.scalars(
                statement.order_by(Message.sequence_no.asc()).limit(limit)
            )
        ).all()
        return tuple(to_message_record(model) for model in models)

    async def next_sequence_no_while_conversation_locked(
        self,
        user_id: int,
        conversation_id: int,
    ) -> int:
        """Allocate the next number after User and Conversation rows are locked."""
        current = await self._session.scalar(
            select(func.max(Message.sequence_no)).where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
            )
        )
        return int(current or 0) + 1

    async def create_user(
        self,
        user_id: int,
        conversation_id: int,
        command: CreateUserMessage,
    ) -> MessageRecord:
        return await self._create(
            Message(
                user_id=user_id,
                conversation_id=conversation_id,
                sequence_no=command.sequence_no,
                role=MessageRole.USER,
                content=command.content,
                client_message_id=command.client_message_id,
                message_metadata=command.metadata,
            )
        )

    async def create_assistant(
        self,
        user_id: int,
        conversation_id: int,
        command: CreateAssistantMessage,
    ) -> MessageRecord:
        tool_calls = (
            [tool_call.model_dump(mode="json") for tool_call in command.tool_calls]
            if command.tool_calls is not None
            else None
        )
        provider_state = (
            command.provider_state.model_dump(mode="json")
            if command.provider_state is not None
            else None
        )
        return await self._create(
            Message(
                user_id=user_id,
                conversation_id=conversation_id,
                sequence_no=command.sequence_no,
                role=MessageRole.ASSISTANT,
                content=command.content,
                tool_calls=tool_calls,
                request_message_id=command.request_message_id,
                provider_state=provider_state,
                message_metadata=command.metadata,
            )
        )

    async def create_tool(
        self,
        user_id: int,
        conversation_id: int,
        command: CreateToolMessage,
    ) -> MessageRecord:
        return await self._create(
            Message(
                user_id=user_id,
                conversation_id=conversation_id,
                sequence_no=command.sequence_no,
                role=MessageRole.TOOL,
                content=command.content,
                tool_call_id=command.tool_call_id,
                request_message_id=command.request_message_id,
                message_metadata=command.metadata,
            )
        )

    async def find_unmatched_tool_calls(
        self,
        user_id: int,
        conversation_id: int,
        *,
        request_message_id: int | None = None,
    ) -> tuple[UnmatchedToolCall, ...]:
        result = await self._session.execute(
            text(
                """
                SELECT
                    assistant.id AS assistant_message_id,
                    assistant.request_message_id,
                    assistant.sequence_no AS assistant_sequence_no,
                    tool_call.ordinality - 1 AS tool_call_index,
                    tool_call.value AS tool_call
                FROM messages AS assistant
                CROSS JOIN LATERAL
                    jsonb_array_elements(assistant.tool_calls)
                    WITH ORDINALITY AS tool_call(value, ordinality)
                LEFT JOIN messages AS tool_message
                    ON tool_message.user_id = :user_id
                    AND tool_message.conversation_id = :conversation_id
                    AND tool_message.status = 'normal'
                    AND tool_message.role = 'tool'
                    AND tool_message.tool_call_id = tool_call.value ->> 'id'
                WHERE assistant.user_id = :user_id
                    AND assistant.conversation_id = :conversation_id
                    AND assistant.status = 'normal'
                    AND assistant.role = 'assistant'
                    AND assistant.tool_calls IS NOT NULL
                    AND (
                        CAST(:request_message_id AS BIGINT) IS NULL
                        OR assistant.request_message_id =
                            CAST(:request_message_id AS BIGINT)
                    )
                    AND tool_message.id IS NULL
                ORDER BY assistant.sequence_no, tool_call.ordinality
                """
            ),
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "request_message_id": request_message_id,
            },
        )
        calls: list[UnmatchedToolCall] = []
        for row in result.mappings():
            calls.append(
                UnmatchedToolCall(
                    assistant_message_id=int(row["assistant_message_id"]),
                    request_message_id=int(row["request_message_id"]),
                    assistant_sequence_no=int(row["assistant_sequence_no"]),
                    tool_call_index=int(row["tool_call_index"]),
                    tool_call=PersistedToolCall.model_validate(row["tool_call"]),
                )
            )
        return tuple(calls)

    async def _create(self, model: Message) -> MessageRecord:
        self._session.add(model)
        await self._session.flush()
        return to_message_record(model)
