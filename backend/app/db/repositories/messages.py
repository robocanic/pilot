"""Tenant-isolated complete Message persistence."""

from __future__ import annotations

from collections.abc import Sequence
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
from backend.app.db.models import Message, Turn
from backend.app.db.repositories.mappers import to_message_record
from sqlalchemy import and_, exists, func, or_, select, text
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

    async def find_by_user_client_message_id(
        self,
        user_id: int,
        client_message_id: UUID,
    ) -> MessageRecord | None:
        """Find a user's Message by client_message_id across all conversations and statuses."""
        model = await self._session.scalar(
            select(Message).where(
                Message.user_id == user_id,
                Message.client_message_id == client_message_id,
            )
        )
        return to_message_record(model) if model is not None else None

    async def list_by_ids(
        self,
        user_id: int,
        conversation_id: int,
        message_ids: Sequence[int],
    ) -> tuple[MessageRecord, ...]:
        """Return normal Messages matching the given IDs within (user_id, conversation_id)."""
        unique_ids = tuple(dict.fromkeys(message_ids))
        if not unique_ids:
            return ()
        models = (
            await self._session.scalars(
                select(Message)
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                    Message.status == RecordStatus.NORMAL,
                    Message.id.in_(unique_ids),
                )
                .order_by(Message.sequence_no.asc(), Message.id.asc())
            )
        ).all()
        return tuple(to_message_record(model) for model in models)

    async def list_step_messages_for_turns(
        self,
        user_id: int,
        conversation_id: int,
        turn_ids: Sequence[int],
        *,
        max_rows: int = 5_000,
    ) -> tuple[MessageRecord, ...]:
        """Return normal step messages for requested normal Turns ordered by sequence_no ASC."""
        unique_turn_ids = tuple(dict.fromkeys(turn_ids))
        if not unique_turn_ids or max_rows <= 0:
            return ()
        models = (
            await self._session.scalars(
                select(Message)
                .join(
                    Turn,
                    and_(
                        Turn.id == Message.turn_id,
                        Turn.user_id == Message.user_id,
                        Turn.conversation_id == Message.conversation_id,
                    ),
                )
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                    Message.status == RecordStatus.NORMAL,
                    Message.turn_id.in_(unique_turn_ids),
                    Turn.status == RecordStatus.NORMAL,
                )
                .order_by(Message.sequence_no.asc(), Message.id.asc())
                .limit(max_rows)
            )
        ).all()
        return tuple(to_message_record(model) for model in models)

    async def list_normal_for_conversation(
        self,
        user_id: int,
        conversation_id: int,
        *,
        sequence_cursor: int | None,
        limit: int,
    ) -> tuple[MessageRecord, ...]:
        if limit <= 0:
            return ()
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

    async def get_latest_user_message_id(
        self,
        user_id: int,
        conversation_id: int,
    ) -> int | None:
        message_id = await self._session.scalar(
            select(Message.id)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.status == RecordStatus.NORMAL,
                Message.role == MessageRole.USER,
            )
            .order_by(Message.sequence_no.desc(), Message.id.desc())
            .limit(1)
        )
        return int(message_id) if message_id is not None else None

    async def list_active_context_window(
        self,
        user_id: int,
        conversation_id: int,
        *,
        max_sequence_no: int,
        message_limit: int,
    ) -> tuple[MessageRecord, ...]:
        """Load the active tail window up to max_sequence_no without splitting tool groups."""
        if message_limit <= 0:
            return ()
        active_turn_exists = exists(
            select(1).where(
                Turn.id == Message.turn_id,
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
                Turn.is_active.is_(True),
            )
        )
        tail_models = (
            await self._session.scalars(
                select(Message)
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                    Message.status == RecordStatus.NORMAL,
                    Message.sequence_no <= max_sequence_no,
                    or_(Message.role == MessageRole.USER, active_turn_exists),
                )
                .order_by(Message.sequence_no.desc())
                .limit(message_limit)
            )
        ).all()
        if not tail_models:
            return ()
        ordered = list(reversed(tail_models))
        earliest = ordered[0]
        if earliest.role is MessageRole.TOOL and earliest.turn_id is not None:
            owning_assistant_seq = await self._session.scalar(
                select(Message.sequence_no)
                .where(
                    Message.user_id == user_id,
                    Message.conversation_id == conversation_id,
                    Message.status == RecordStatus.NORMAL,
                    Message.turn_id == earliest.turn_id,
                    Message.role == MessageRole.ASSISTANT,
                    Message.tool_calls.is_not(None),
                    Message.sequence_no < earliest.sequence_no,
                )
                .order_by(Message.sequence_no.desc())
                .limit(1)
            )
            if owning_assistant_seq is not None:
                prefix_models = (
                    await self._session.scalars(
                        select(Message)
                        .where(
                            Message.user_id == user_id,
                            Message.conversation_id == conversation_id,
                            Message.status == RecordStatus.NORMAL,
                            Message.turn_id == earliest.turn_id,
                            Message.sequence_no >= owning_assistant_seq,
                            Message.sequence_no < earliest.sequence_no,
                        )
                        .order_by(Message.sequence_no.asc())
                    )
                ).all()
                ordered = [*prefix_models, *ordered]
        return tuple(to_message_record(model) for model in ordered)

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
                turn_id=command.turn_id,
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
                turn_id=command.turn_id,
                message_metadata=command.metadata,
            )
        )

    async def find_unmatched_tool_calls(
        self,
        user_id: int,
        conversation_id: int,
        *,
        request_message_id: int | None = None,
        turn_id: int | None = None,
    ) -> tuple[UnmatchedToolCall, ...]:
        result = await self._session.execute(
            text(
                """
                SELECT
                    assistant.id AS assistant_message_id,
                    assistant.request_message_id,
                    assistant.turn_id,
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
                    AND tool_message.turn_id = assistant.turn_id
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
                    AND (
                        CAST(:turn_id AS BIGINT) IS NULL
                        OR assistant.turn_id = CAST(:turn_id AS BIGINT)
                    )
                    AND tool_message.id IS NULL
                ORDER BY assistant.sequence_no, tool_call.ordinality
                """
            ),
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "request_message_id": request_message_id,
                "turn_id": turn_id,
            },
        )
        calls: list[UnmatchedToolCall] = []
        for row in result.mappings():
            calls.append(
                UnmatchedToolCall(
                    assistant_message_id=int(row["assistant_message_id"]),
                    request_message_id=int(row["request_message_id"]),
                    turn_id=int(row["turn_id"]),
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
