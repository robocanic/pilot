"""Conversation CRUD and ordered Message history orchestration."""

from __future__ import annotations

from http import HTTPStatus

from backend.app.agent import AgentStatus
from backend.app.common.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    ConversationCursor,
    ConversationRecord,
    ConversationRepository,
    CreateConversation,
    MessageRecord,
    MessageRepository,
    TurnRecord,
    TurnRepository,
    UserRepository,
    session_scope,
)
from backend.app.schemas.common import (
    DEFAULT_CONVERSATION_TITLE,
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
)
from pydantic import BaseModel, ConfigDict, Field


class ConversationPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[ConversationRecord, ...]
    next_cursor: ConversationCursor | None


class MessagePage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[MessageRecord, ...]
    next_sequence_no: int | None = Field(default=None, gt=0)


class ConversationService:
    """Business transactions for tenant-isolated Conversation HTTP APIs."""

    def __init__(self, session_factory: AsyncSessionFactory) -> None:
        self._session_factory = session_factory

    async def create(
        self,
        *,
        user_id: int,
        title: str = DEFAULT_CONVERSATION_TITLE,
    ) -> ConversationRecord:
        async with session_scope(self._session_factory) as session:
            user = await UserRepository(session).get_normal_by_id(user_id)
            if user is None:
                raise _current_user_unavailable()
            return await ConversationRepository(session).create_for_user(
                user_id,
                CreateConversation(title=title),
            )

    async def get(
        self,
        *,
        user_id: int,
        conversation_id: int,
    ) -> ConversationRecord:
        async with session_scope(self._session_factory) as session:
            record = await ConversationRepository(session).get_normal_for_user(
                user_id,
                conversation_id,
            )
            if record is None:
                raise _conversation_not_found()
            return record

    async def list(
        self,
        *,
        user_id: int,
        cursor: ConversationCursor | None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> ConversationPage:
        _validate_limit(limit)
        async with session_scope(self._session_factory) as session:
            records = await ConversationRepository(session).list_normal_for_user(
                user_id,
                cursor=cursor,
                limit=limit + 1,
            )
        items = records[:limit]
        next_cursor = (
            ConversationCursor(
                updated_at=items[-1].updated_at,
                id=items[-1].id,
            )
            if len(records) > limit
            else None
        )
        return ConversationPage(items=items, next_cursor=next_cursor)

    async def update_title(
        self,
        *,
        user_id: int,
        conversation_id: int,
        title: str,
    ) -> ConversationRecord:
        async with session_scope(self._session_factory) as session:
            record = await ConversationRepository(session).update_title(
                user_id,
                conversation_id,
                title=title,
            )
            if record is None:
                raise _conversation_not_found()
            return record

    async def delete(
        self,
        *,
        user_id: int,
        conversation_id: int,
    ) -> None:
        async with session_scope(self._session_factory) as session:
            users = UserRepository(session)
            conversations = ConversationRepository(session)
            user = await users.lock_normal_by_id(user_id)
            if user is None:
                raise _current_user_unavailable()
            conversation = await conversations.lock_normal_for_user(
                user_id,
                conversation_id,
            )
            if conversation is None:
                raise _conversation_not_found()
            if conversation.agent_status is AgentStatus.RUNNING:
                raise _conversation_busy()
            deleted = await conversations.soft_delete_with_messages(
                user_id,
                conversation_id,
            )
            if deleted is None:
                raise _conversation_busy()

    async def list_messages(
        self,
        *,
        user_id: int,
        conversation_id: int,
        sequence_cursor: int | None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> MessagePage:
        _validate_limit(limit)
        async with session_scope(self._session_factory) as session:
            conversation = await ConversationRepository(session).get_normal_for_user(
                user_id,
                conversation_id,
            )
            if conversation is None:
                raise _conversation_not_found()
            records = await MessageRepository(session).list_normal_for_conversation(
                user_id,
                conversation_id,
                sequence_cursor=sequence_cursor,
                limit=limit + 1,
            )
        items = records[:limit]
        next_sequence_no = items[-1].sequence_no if len(records) > limit else None
        return MessagePage(items=items, next_sequence_no=next_sequence_no)

    async def list_active_turns(
        self,
        *,
        user_id: int,
        conversation_id: int,
    ) -> tuple[TurnRecord, ...]:
        async with session_scope(self._session_factory) as session:
            conversation = await ConversationRepository(session).get_normal_for_user(
                user_id,
                conversation_id,
            )
            if conversation is None:
                raise _conversation_not_found()
            return await TurnRepository(session).list_active_for_conversation(
                user_id,
                conversation_id,
            )


def _validate_limit(limit: int) -> None:
    if limit < 1 or limit > MAX_PAGE_SIZE:
        raise AppError(
            code="invalid_page_size",
            message=f"Page size must be between 1 and {MAX_PAGE_SIZE}.",
            http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
        )


def _conversation_not_found() -> AppError:
    return AppError(
        code="conversation_not_found",
        message="Conversation not found.",
        http_status=HTTPStatus.NOT_FOUND,
    )


def _current_user_unavailable() -> AppError:
    return AppError(
        code="current_user_unavailable",
        message="The current user is unavailable.",
        http_status=HTTPStatus.SERVICE_UNAVAILABLE,
    )


def _conversation_busy() -> AppError:
    return AppError(
        code="conversation_agent_busy",
        message="This conversation already has a running agent loop.",
        http_status=HTTPStatus.CONFLICT,
    )
