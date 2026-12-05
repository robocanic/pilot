"""Tenant-isolated Conversation queries and state transitions."""

from __future__ import annotations

from backend.app.agent import AgentStatus
from backend.app.db.base import RecordStatus
from backend.app.db.entities import (
    ConversationCursor,
    ConversationRecord,
    CreateConversation,
)
from backend.app.db.models import Conversation, Message, Turn
from backend.app.db.repositories.mappers import to_conversation_record
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement


class ConversationRepository:
    """Conversation persistence requiring user scope on every operation."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_for_user(
        self,
        user_id: int,
        command: CreateConversation,
    ) -> ConversationRecord:
        model = Conversation(user_id=user_id, title=command.title)
        self._session.add(model)
        await self._session.flush()
        return to_conversation_record(model)

    async def get_normal_for_user(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        model = await self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.status == RecordStatus.NORMAL,
            )
        )
        return to_conversation_record(model) if model is not None else None

    async def lock_normal_for_user(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        """Acquire a Conversation lock after the caller has locked its User."""
        model = await self._session.scalar(
            select(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.status == RecordStatus.NORMAL,
            )
            .with_for_update()
        )
        return to_conversation_record(model) if model is not None else None

    async def list_normal_for_user(
        self,
        user_id: int,
        *,
        cursor: ConversationCursor | None,
        limit: int,
    ) -> tuple[ConversationRecord, ...]:
        statement = select(Conversation).where(
            Conversation.user_id == user_id,
            Conversation.status == RecordStatus.NORMAL,
        )
        if cursor is not None:
            statement = statement.where(
                or_(
                    Conversation.updated_at < cursor.updated_at,
                    and_(
                        Conversation.updated_at == cursor.updated_at,
                        Conversation.id < cursor.id,
                    ),
                )
            )
        statement = statement.order_by(
            Conversation.updated_at.desc(),
            Conversation.id.desc(),
        ).limit(limit)
        models = (await self._session.scalars(statement)).all()
        return tuple(to_conversation_record(model) for model in models)

    async def count_running_for_user(self, user_id: int) -> int:
        count = await self._session.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(
                Conversation.user_id == user_id,
                Conversation.status == RecordStatus.NORMAL,
                Conversation.agent_status == AgentStatus.RUNNING,
            )
        )
        return int(count or 0)

    async def update_title(
        self,
        user_id: int,
        conversation_id: int,
        *,
        title: str,
    ) -> ConversationRecord | None:
        return await self._update_and_return(
            user_id,
            conversation_id,
            values={"title": title, "updated_at": func.clock_timestamp()},
        )

    async def mark_running(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        """Atomically claim a non-running Conversation after lock-order checks."""
        return await self._update_and_return(
            user_id,
            conversation_id,
            extra_predicate=Conversation.agent_status != AgentStatus.RUNNING,
            values={
                "agent_status": AgentStatus.RUNNING,
                "last_error_code": None,
                "last_error_message": None,
                "agent_started_at": func.clock_timestamp(),
                "agent_finished_at": None,
                "updated_at": func.clock_timestamp(),
            },
        )

    async def mark_idle(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        return await self._update_and_return(
            user_id,
            conversation_id,
            values={
                "agent_status": AgentStatus.IDLE,
                "last_error_code": None,
                "last_error_message": None,
                "agent_finished_at": func.clock_timestamp(),
                "updated_at": func.clock_timestamp(),
            },
        )

    async def mark_failed(
        self,
        user_id: int,
        conversation_id: int,
        *,
        error_code: str,
        error_message: str,
    ) -> ConversationRecord | None:
        return await self._update_and_return(
            user_id,
            conversation_id,
            values={
                "agent_status": AgentStatus.FAILED,
                "last_error_code": error_code,
                "last_error_message": error_message,
                "agent_finished_at": func.clock_timestamp(),
                "updated_at": func.clock_timestamp(),
            },
        )

    async def soft_delete_with_messages(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        """Soft-delete a non-running Conversation, its Turns, and its Messages."""
        changed_at = func.clock_timestamp()
        conversation = await self._update_and_return(
            user_id,
            conversation_id,
            extra_predicate=Conversation.agent_status != AgentStatus.RUNNING,
            values={"status": RecordStatus.DELETED, "updated_at": changed_at},
        )
        if conversation is None:
            return None
        await self._session.execute(
            update(Turn)
            .where(
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
            )
            .values(status=RecordStatus.DELETED, updated_at=changed_at)
        )
        await self._session.execute(
            update(Message)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.status == RecordStatus.NORMAL,
            )
            .values(status=RecordStatus.DELETED, updated_at=changed_at)
        )
        return conversation

    async def list_running_for_recovery(self, user_id: int) -> tuple[ConversationRecord, ...]:
        """Return this user's stale running Conversations for startup repair."""
        models = (
            await self._session.scalars(
                select(Conversation)
                .where(
                    Conversation.user_id == user_id,
                    Conversation.status == RecordStatus.NORMAL,
                    Conversation.agent_status == AgentStatus.RUNNING,
                )
                .order_by(Conversation.id)
            )
        ).all()
        return tuple(to_conversation_record(model) for model in models)

    async def list_all_running_for_recovery(self) -> tuple[ConversationRecord, ...]:
        """Return every stale loop for the internal startup recovery process."""
        models = (
            await self._session.scalars(
                select(Conversation)
                .where(
                    Conversation.status == RecordStatus.NORMAL,
                    Conversation.agent_status == AgentStatus.RUNNING,
                )
                .order_by(Conversation.user_id, Conversation.id)
            )
        ).all()
        return tuple(to_conversation_record(model) for model in models)

    async def _update_and_return(
        self,
        user_id: int,
        conversation_id: int,
        *,
        values: dict[str, object],
        extra_predicate: ColumnElement[bool] | None = None,
    ) -> ConversationRecord | None:
        predicates = [
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Conversation.status == RecordStatus.NORMAL,
        ]
        if extra_predicate is not None:
            predicates.append(extra_predicate)
        statement = update(Conversation).where(*predicates).values(**values).returning(Conversation)
        model = (await self._session.scalars(statement)).one_or_none()
        return to_conversation_record(model) if model is not None else None
