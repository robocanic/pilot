"""Tenant-isolated Conversation queries and state transitions."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.app.agent import AgentStatus, TurnStatus
from backend.app.db.base import RecordStatus
from backend.app.db.entities import (
    ConversationCursor,
    ConversationRecord,
    ConversationWithActiveTurn,
    CreateConversation,
)
from backend.app.db.models import Conversation, Message, Turn
from backend.app.db.repositories.mappers import to_conversation_record
from sqlalchemy import and_, exists, func, insert, literal, select, true, tuple_, update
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

    async def create_running_for_user(
        self,
        user_id: int,
        command: CreateConversation,
    ) -> ConversationRecord:
        """Insert a Conversation already claimed in RUNNING state with agent_started_at set."""
        now_ts = datetime.now(UTC)
        statement = (
            insert(Conversation)
            .values(
                user_id=user_id,
                title=command.title,
                agent_status=AgentStatus.RUNNING,
                agent_started_at=now_ts,
                agent_finished_at=None,
                last_error_code=None,
                last_error_message=None,
                created_at=now_ts,
                updated_at=now_ts,
            )
            .returning(Conversation)
        )
        model = (await self._session.scalars(statement)).one()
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

    async def get_normal_with_active_turn(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationWithActiveTurn | None:
        """Read a normal Conversation and its currently running active Turn in one MVCC query."""
        active_turn = (
            select(Turn.id.label("active_turn_id"))
            .where(
                Turn.user_id == user_id,
                Turn.conversation_id == Conversation.id,
                Turn.status == RecordStatus.NORMAL,
                Turn.is_active.is_(True),
                Turn.turn_status == TurnStatus.RUNNING,
            )
            .order_by(Turn.turn_no.desc(), Turn.id.desc())
            .limit(1)
            .lateral("active_turn")
        )
        statement = (
            select(Conversation, active_turn.c.active_turn_id)
            .outerjoin(active_turn, true())
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.status == RecordStatus.NORMAL,
            )
        )
        row = (await self._session.execute(statement)).one_or_none()
        if row is None:
            return None
        conversation_model, active_turn_id = row[0], row[1]
        return ConversationWithActiveTurn(
            conversation=to_conversation_record(conversation_model),
            active_turn_id=int(active_turn_id) if active_turn_id is not None else None,
        )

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
        if limit <= 0:
            return ()
        statement = select(Conversation).where(
            Conversation.user_id == user_id,
            Conversation.status == RecordStatus.NORMAL,
        )
        if cursor is not None:
            statement = statement.where(
                tuple_(Conversation.updated_at, Conversation.id)
                < tuple_(literal(cursor.updated_at), literal(cursor.id))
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
        now_ts = datetime.now(UTC)
        return await self._update_and_return(
            user_id,
            conversation_id,
            extra_predicate=Conversation.agent_status != AgentStatus.RUNNING,
            values={
                "agent_status": AgentStatus.RUNNING,
                "last_error_code": None,
                "last_error_message": None,
                "agent_started_at": now_ts,
                "agent_finished_at": None,
                "updated_at": now_ts,
            },
        )

    async def mark_idle(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        now_ts = datetime.now(UTC)
        return await self._update_and_return(
            user_id,
            conversation_id,
            extra_predicate=Conversation.agent_status == AgentStatus.RUNNING,
            values={
                "agent_status": AgentStatus.IDLE,
                "last_error_code": None,
                "last_error_message": None,
                "agent_finished_at": now_ts,
                "updated_at": now_ts,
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
        now_ts = datetime.now(UTC)
        return await self._update_and_return(
            user_id,
            conversation_id,
            extra_predicate=Conversation.agent_status == AgentStatus.RUNNING,
            values={
                "agent_status": AgentStatus.FAILED,
                "last_error_code": error_code,
                "last_error_message": error_message,
                "agent_finished_at": now_ts,
                "updated_at": now_ts,
            },
        )

    async def soft_delete_with_messages(
        self,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord | None:
        """Soft-delete a non-running Conversation, its Turns, and its Messages."""
        changed_at = datetime.now(UTC)
        no_running_turn = ~exists(
            select(1).where(
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
                Turn.turn_status == TurnStatus.RUNNING,
            )
        )
        conversation = await self._update_and_return(
            user_id,
            conversation_id,
            extra_predicate=and_(
                Conversation.agent_status != AgentStatus.RUNNING,
                no_running_turn,
            ),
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

    async def list_running_for_recovery_batch(
        self,
        *,
        user_id: int | None = None,
        after_id: int = 0,
        limit: int = 200,
    ) -> tuple[ConversationRecord, ...]:
        """Return one bounded keyset batch of running Conversations for orphan repair."""
        if limit <= 0:
            return ()
        predicates: list[ColumnElement[bool]] = [
            Conversation.status == RecordStatus.NORMAL,
            Conversation.agent_status == AgentStatus.RUNNING,
            Conversation.id > after_id,
        ]
        if user_id is not None:
            predicates.append(Conversation.user_id == user_id)
        models = (
            await self._session.scalars(
                select(Conversation)
                .where(*predicates)
                .order_by(Conversation.id.asc())
                .limit(limit)
            )
        ).all()
        return tuple(to_conversation_record(model) for model in models)

    async def list_running_for_recovery(self, user_id: int) -> tuple[ConversationRecord, ...]:
        """Return this user's stale running Conversations for startup repair."""
        return await self.list_running_for_recovery_batch(user_id=user_id, limit=200)

    async def list_all_running_for_recovery(self) -> tuple[ConversationRecord, ...]:
        """Return every stale loop for the internal startup recovery process."""
        return await self.list_running_for_recovery_batch(user_id=None, limit=200)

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
