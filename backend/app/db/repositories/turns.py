"""Tenant-isolated Turn persistence and lifecycle transitions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.app.agent import MessageRole, TurnStatus, TurnStreamState, TurnUsage
from backend.app.db.base import RecordStatus
from backend.app.db.entities import CreateTurn, TurnRecord
from backend.app.db.models import Conversation, Message, Turn
from backend.app.db.repositories.mappers import to_turn_record
from sqlalchemy import and_, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement


class TurnRepository:
    """Authoritative Turn persistence; callers own transactions and row locks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_turn_no_while_conversation_locked(
        self,
        user_id: int,
        conversation_id: int,
    ) -> int:
        """Allocate the next turn number after User and Conversation rows are locked."""
        current = await self._session.scalar(
            select(func.max(Turn.turn_no)).where(
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
            )
        )
        return int(current or 0) + 1

    async def create_running(
        self,
        user_id: int,
        conversation_id: int,
        command: CreateTurn,
    ) -> TurnRecord:
        """Insert a running Turn and return the database-populated immutable record."""
        now_ts = datetime.now(UTC)
        lease_expires_at: object = (
            func.clock_timestamp() + timedelta(seconds=command.lease_ttl_seconds)
            if command.lease_ttl_seconds is not None
            else None
        )
        statement = (
            insert(Turn)
            .values(
                user_id=user_id,
                conversation_id=conversation_id,
                turn_no=command.turn_no,
                parent_turn_id=command.parent_turn_id,
                request_message_id=command.request_message_id,
                attempt_no=command.attempt_no,
                is_active=command.is_active,
                turn_status=TurnStatus.RUNNING,
                provider=command.provider,
                model=command.model,
                started_at=now_ts,
                created_at=now_ts,
                updated_at=now_ts,
                lease_owner=command.lease_owner,
                lease_expires_at=lease_expires_at,
            )
            .returning(Turn)
        )
        model = (await self._session.scalars(statement)).one()
        return to_turn_record(model)

    async def renew_lease(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
        *,
        lease_owner: str,
        lease_ttl_seconds: float,
    ) -> bool:
        """Extend the lease for a running Turn owned by lease_owner."""
        if lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")
        statement = (
            update(Turn)
            .where(
                Turn.id == turn_id,
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
                Turn.turn_status == TurnStatus.RUNNING,
                or_(Turn.lease_owner == lease_owner, Turn.lease_owner.is_(None)),
            )
            .values(
                lease_owner=lease_owner,
                lease_expires_at=func.clock_timestamp() + timedelta(seconds=lease_ttl_seconds),
            )
            .returning(Turn.id)
        )
        return (await self._session.scalar(statement)) is not None

    async def get_normal_for_user(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnRecord | None:
        model = await self._session.scalar(
            select(Turn).where(
                Turn.id == turn_id,
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
            )
        )
        return to_turn_record(model) if model is not None else None

    async def get_latest_active_for_conversation(
        self,
        user_id: int,
        conversation_id: int,
    ) -> TurnRecord | None:
        model = await self._session.scalar(
            select(Turn)
            .where(
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
                Turn.is_active.is_(True),
            )
            .order_by(Turn.turn_no.desc(), Turn.id.desc())
            .limit(1)
        )
        return to_turn_record(model) if model is not None else None

    async def get_active_by_request_message_id(
        self,
        user_id: int,
        conversation_id: int,
        request_message_id: int,
    ) -> TurnRecord | None:
        model = await self._session.scalar(
            select(Turn).where(
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.request_message_id == request_message_id,
                Turn.status == RecordStatus.NORMAL,
                Turn.is_active.is_(True),
            )
        )
        return to_turn_record(model) if model is not None else None

    async def list_active_for_conversation(
        self,
        user_id: int,
        conversation_id: int,
    ) -> tuple[TurnRecord, ...]:
        models = (
            await self._session.scalars(
                select(Turn)
                .where(
                    Turn.user_id == user_id,
                    Turn.conversation_id == conversation_id,
                    Turn.status == RecordStatus.NORMAL,
                    Turn.is_active.is_(True),
                )
                .order_by(Turn.turn_no.asc(), Turn.id.asc())
            )
        ).all()
        return tuple(to_turn_record(model) for model in models)

    async def list_active_page_desc(
        self,
        user_id: int,
        conversation_id: int,
        *,
        before_turn_no: int | None,
        limit: int,
    ) -> tuple[TurnRecord, ...]:
        """Return one descending page of normal active Turns strictly before before_turn_no."""
        if limit <= 0:
            return ()
        statement = select(Turn).where(
            Turn.user_id == user_id,
            Turn.conversation_id == conversation_id,
            Turn.status == RecordStatus.NORMAL,
            Turn.is_active.is_(True),
        )
        if before_turn_no is not None:
            statement = statement.where(Turn.turn_no < before_turn_no)
        models = (
            await self._session.scalars(statement.order_by(Turn.turn_no.desc()).limit(limit))
        ).all()
        return tuple(to_turn_record(model) for model in models)

    async def get_running_turn_id(
        self,
        user_id: int,
        conversation_id: int,
    ) -> int | None:
        """Return the ID of the conversation's currently running active Turn, if any."""
        turn_id = await self._session.scalar(
            select(Turn.id)
            .where(
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
                Turn.is_active.is_(True),
                Turn.turn_status == TurnStatus.RUNNING,
            )
            .order_by(Turn.turn_no.desc(), Turn.id.desc())
            .limit(1)
        )
        return int(turn_id) if turn_id is not None else None

    async def get_turn_stream_state(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
    ) -> TurnStreamState | None:
        """Verify Conversation and Turn ownership/status in a single JOIN for SSE access."""
        turn_status = await self._session.scalar(
            select(Turn.turn_status)
            .join(
                Conversation,
                and_(
                    Conversation.id == Turn.conversation_id,
                    Conversation.user_id == Turn.user_id,
                ),
            )
            .where(
                Turn.id == turn_id,
                Turn.user_id == user_id,
                Turn.conversation_id == conversation_id,
                Turn.status == RecordStatus.NORMAL,
                Conversation.status == RecordStatus.NORMAL,
            )
        )
        if turn_status is None:
            return None
        return TurnStreamState(
            user_id=user_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            turn_status=turn_status,
        )

    async def list_running_for_recovery_batch(
        self,
        *,
        user_id: int | None = None,
        after_id: int = 0,
        limit: int = 200,
        include_unexpired: bool = False,
    ) -> tuple[TurnRecord, ...]:
        """Return one bounded keyset batch of stale running Turns eligible for recovery."""
        if limit <= 0:
            return ()
        predicates: list[ColumnElement[bool]] = [
            Turn.status == RecordStatus.NORMAL,
            Turn.turn_status == TurnStatus.RUNNING,
            Turn.id > after_id,
        ]
        if user_id is not None:
            predicates.append(Turn.user_id == user_id)
        if not include_unexpired:
            predicates.append(
                or_(
                    Turn.lease_expires_at.is_(None),
                    Turn.lease_expires_at <= func.clock_timestamp(),
                )
            )
        models = (
            await self._session.scalars(
                select(Turn)
                .where(*predicates)
                .order_by(Turn.id.asc())
                .limit(limit)
            )
        ).all()
        return tuple(to_turn_record(model) for model in models)

    async def list_running_for_recovery(
        self,
        user_id: int,
        *,
        include_unexpired: bool = False,
    ) -> tuple[TurnRecord, ...]:
        """Return this user's stale running Turns for recovery."""
        return await self.list_running_for_recovery_batch(
            user_id=user_id,
            limit=200,
            include_unexpired=include_unexpired,
        )

    async def list_all_running_for_recovery(
        self,
        *,
        include_unexpired: bool = False,
    ) -> tuple[TurnRecord, ...]:
        """Return stale running Turns across all users for recovery."""
        return await self.list_running_for_recovery_batch(
            user_id=None,
            limit=200,
            include_unexpired=include_unexpired,
        )

    async def record_model_step(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
        *,
        first_token_at: datetime | None,
        step_usage: TurnUsage | None,
    ) -> TurnRecord | None:
        """Increment model calls, preserve first_token_at, and accumulate token usage."""
        values: dict[str, object] = {
            "model_calls": Turn.model_calls + 1,
            "updated_at": func.clock_timestamp(),
        }
        if first_token_at is not None:
            values["first_token_at"] = func.coalesce(Turn.first_token_at, first_token_at)
        if step_usage is not None:
            values["input_tokens"] = (
                func.coalesce(Turn.input_tokens, 0) + step_usage.input_tokens
            )
            values["output_tokens"] = (
                func.coalesce(Turn.output_tokens, 0) + step_usage.output_tokens
            )
            values["total_tokens"] = (
                func.coalesce(Turn.total_tokens, 0) + step_usage.total_tokens
            )
        return await self._update_and_return(
            user_id,
            conversation_id,
            turn_id,
            extra_predicate=Turn.turn_status == TurnStatus.RUNNING,
            values=values,
        )

    async def increment_tool_calls(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
        *,
        delta: int = 1,
    ) -> TurnRecord | None:
        if delta <= 0:
            raise ValueError("delta must be positive")
        return await self._update_and_return(
            user_id,
            conversation_id,
            turn_id,
            extra_predicate=Turn.turn_status == TurnStatus.RUNNING,
            values={
                "tool_calls": Turn.tool_calls + delta,
                "updated_at": func.clock_timestamp(),
            },
        )

    async def mark_completed(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
        *,
        final_message_id: int,
        first_token_at: datetime | None,
        finished_at: datetime | None = None,
    ) -> TurnRecord | None:
        completed_at = finished_at if finished_at is not None else datetime.now(UTC)
        values: dict[str, object] = {
            "turn_status": TurnStatus.COMPLETED,
            "final_message_id": final_message_id,
            "finished_at": completed_at,
            "error_code": None,
            "error_message": None,
            "lease_owner": None,
            "lease_expires_at": None,
            "updated_at": completed_at,
        }
        if first_token_at is not None:
            values["first_token_at"] = func.coalesce(Turn.first_token_at, first_token_at)
        final_message_valid = exists(
            select(1).where(
                Message.id == final_message_id,
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.turn_id == turn_id,
                Message.role == MessageRole.ASSISTANT,
                Message.status == RecordStatus.NORMAL,
            )
        )
        return await self._update_and_return(
            user_id,
            conversation_id,
            turn_id,
            extra_predicate=and_(Turn.turn_status == TurnStatus.RUNNING, final_message_valid),
            values=values,
        )

    async def mark_failed(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
        *,
        error_code: str,
        error_message: str,
        first_token_at: datetime | None,
    ) -> TurnRecord | None:
        finished_at = datetime.now(UTC)
        values: dict[str, object] = {
            "turn_status": TurnStatus.FAILED,
            "finished_at": finished_at,
            "error_code": error_code,
            "error_message": error_message,
            "lease_owner": None,
            "lease_expires_at": None,
            "updated_at": finished_at,
        }
        if first_token_at is not None:
            values["first_token_at"] = func.coalesce(Turn.first_token_at, first_token_at)
        return await self._update_and_return(
            user_id,
            conversation_id,
            turn_id,
            extra_predicate=Turn.turn_status == TurnStatus.RUNNING,
            values=values,
        )

    async def _update_and_return(
        self,
        user_id: int,
        conversation_id: int,
        turn_id: int,
        *,
        values: dict[str, object],
        extra_predicate: ColumnElement[bool] | None = None,
    ) -> TurnRecord | None:
        predicates: list[ColumnElement[bool]] = [
            Turn.id == turn_id,
            Turn.user_id == user_id,
            Turn.conversation_id == conversation_id,
            Turn.status == RecordStatus.NORMAL,
        ]
        if extra_predicate is not None:
            predicates.append(extra_predicate)
        statement = update(Turn).where(*predicates).values(**values).returning(Turn)
        model = (await self._session.scalars(statement)).one_or_none()
        return to_turn_record(model) if model is not None else None
