"""Atomic Turn submission (new conversation or follow-up) and post-commit Agent launch."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from http import HTTPStatus
from uuid import UUID

from backend.app.agent import (
    AgentExecutionContext,
    AgentLoopLaunchRequest,
    AgentStatus,
    BaseAgentLoopLauncher,
    MessageRole,
)
from backend.app.common.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRecord,
    ConversationRepository,
    CreateConversation,
    CreateTurn,
    CreateUserMessage,
    MessageRecord,
    MessageRepository,
    RecordStatus,
    TurnRecord,
    TurnRepository,
    UserRepository,
    extract_constraint_name,
    read_only_scope,
    session_scope,
)
from backend.app.schemas.common import (
    AUTO_CONVERSATION_TITLE_LENGTH,
    DEFAULT_CONVERSATION_TITLE,
    MAX_CONVERSATION_TITLE_LENGTH,
)
from backend.app.services.errors import (
    conversation_busy,
    conversation_not_found,
    current_user_unavailable,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

_LOGGER = logging.getLogger(__name__)
_USER_CLIENT_MESSAGE_CONSTRAINT = "uq_messages_user_client_message"


class TurnSubmissionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation: ConversationRecord
    active_turn_id: int | None = Field(default=None, gt=0)
    user_message: MessageRecord
    turn: TurnRecord
    final_message: MessageRecord | None = None
    idempotent_replay: bool


class MessageSubmissionService:
    """Enforce lock order, user-scoped idempotency, quota, commit, and launch ordering."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        launcher: BaseAgentLoopLauncher,
        *,
        max_active_loops_per_user: int,
        max_message_length: int,
        provider_name: str,
        model_name: str,
        lease_owner: str | None = None,
        lease_ttl_seconds: float | None = None,
    ) -> None:
        if max_active_loops_per_user <= 0:
            raise ValueError("max_active_loops_per_user must be positive")
        if max_message_length <= 0:
            raise ValueError("max_message_length must be positive")
        if not provider_name.strip():
            raise ValueError("provider_name must not be blank")
        if not model_name.strip():
            raise ValueError("model_name must not be blank")
        self._session_factory = session_factory
        self._launcher = launcher
        self._max_active_loops_per_user = max_active_loops_per_user
        self._max_message_length = max_message_length
        self._provider_name = provider_name
        self._model_name = model_name
        self._lease_owner = lease_owner
        self._lease_ttl_seconds = lease_ttl_seconds

    async def submit(
        self,
        *,
        user_id: int,
        conversation_id: int | None,
        content: str,
        client_message_id: UUID,
        title: str | None = None,
    ) -> TurnSubmissionResult:
        if not content.strip():
            raise AppError(
                code="invalid_message_content",
                message="Message content must not be blank.",
                http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        if len(content) > self._max_message_length:
            raise AppError(
                code="message_too_long",
                message=f"Message content exceeds {self._max_message_length} characters.",
                http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        cleaned_title: str | None = None
        if title is not None:
            if conversation_id is not None:
                raise AppError(
                    code="invalid_conversation_title",
                    message="Title cannot be specified when conversation_id is provided.",
                    http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
                )
            cleaned_title = title.strip()
            if not cleaned_title or len(cleaned_title) > MAX_CONVERSATION_TITLE_LENGTH:
                raise AppError(
                    code="invalid_conversation_title",
                    message=(
                        f"Conversation title must be between 1 and "
                        f"{MAX_CONVERSATION_TITLE_LENGTH} characters."
                    ),
                    http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
                )

        try:
            if conversation_id is None:
                result = await self._persist_new_conversation_submission(
                    user_id=user_id,
                    content=content,
                    client_message_id=client_message_id,
                    title=cleaned_title,
                )
            else:
                result = await self._persist_existing_conversation_submission(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    content=content,
                    client_message_id=client_message_id,
                )
        except IntegrityError as exc:
            constraint = extract_constraint_name(exc)
            if constraint is not None and constraint != _USER_CLIENT_MESSAGE_CONSTRAINT:
                raise _message_persistence_failed() from exc
            replay = await self._resolve_integrity_error(
                user_id=user_id,
                conversation_id=conversation_id,
                client_message_id=client_message_id,
            )
            if replay is None:
                raise _message_persistence_failed() from exc
            result = replay

        if result.idempotent_replay:
            return result

        target_conversation_id = result.conversation.id
        request = AgentLoopLaunchRequest(
            context=AgentExecutionContext(
                user_id=user_id,
                conversation_id=target_conversation_id,
                request_message_id=result.user_message.id,
                turn_id=result.turn.id,
            )
        )
        try:
            self._launcher.start(request)
        except asyncio.CancelledError:
            await self._best_effort_repair_launch_failure(
                user_id=user_id,
                conversation_id=target_conversation_id,
                request_message_id=result.user_message.id,
                turn_id=result.turn.id,
                claimed_started_at=result.conversation.agent_started_at,
            )
            raise
        except AppError:
            await self._best_effort_repair_launch_failure(
                user_id=user_id,
                conversation_id=target_conversation_id,
                request_message_id=result.user_message.id,
                turn_id=result.turn.id,
                claimed_started_at=result.conversation.agent_started_at,
            )
            raise
        except Exception as exc:
            await self._best_effort_repair_launch_failure(
                user_id=user_id,
                conversation_id=target_conversation_id,
                request_message_id=result.user_message.id,
                turn_id=result.turn.id,
                claimed_started_at=result.conversation.agent_started_at,
            )
            raise AppError(
                code="agent_launcher_unavailable",
                message="The agent loop could not be started.",
                http_status=HTTPStatus.SERVICE_UNAVAILABLE,
            ) from exc
        return result

    async def _persist_new_conversation_submission(
        self,
        *,
        user_id: int,
        content: str,
        client_message_id: UUID,
        title: str | None,
    ) -> TurnSubmissionResult:
        async with session_scope(self._session_factory) as session:
            users = UserRepository(session)
            conversations = ConversationRepository(session)
            messages = MessageRepository(session)
            turns = TurnRepository(session)

            if await users.lock_normal_by_id(user_id) is None:
                raise _current_user_unavailable()

            existing = await messages.find_by_user_client_message_id(
                user_id,
                client_message_id,
            )
            if existing is not None:
                return await self._replay_for_new_conversation(
                    session,
                    user_id=user_id,
                    existing=existing,
                )

            running_count = await conversations.count_running_for_user(user_id)
            if running_count >= self._max_active_loops_per_user:
                raise _quota_exceeded()

            resolved_title = title if title is not None else _derive_title(content)
            conversation = await conversations.create_running_for_user(
                user_id,
                CreateConversation(title=resolved_title),
            )
            message = await messages.create_user(
                user_id,
                conversation.id,
                CreateUserMessage(
                    sequence_no=1,
                    content=content,
                    client_message_id=client_message_id,
                ),
            )
            turn = await turns.create_running(
                user_id,
                conversation.id,
                CreateTurn(
                    turn_no=1,
                    parent_turn_id=None,
                    request_message_id=message.id,
                    attempt_no=1,
                    is_active=True,
                    provider=self._provider_name,
                    model=self._model_name,
                    lease_owner=self._lease_owner,
                    lease_ttl_seconds=self._lease_ttl_seconds,
                ),
            )
            return TurnSubmissionResult(
                conversation=conversation,
                active_turn_id=turn.id,
                user_message=message,
                turn=turn,
                final_message=None,
                idempotent_replay=False,
            )

    async def _persist_existing_conversation_submission(
        self,
        *,
        user_id: int,
        conversation_id: int,
        content: str,
        client_message_id: UUID,
    ) -> TurnSubmissionResult:
        async with session_scope(self._session_factory) as session:
            users = UserRepository(session)
            conversations = ConversationRepository(session)
            messages = MessageRepository(session)
            turns = TurnRepository(session)

            if await users.lock_normal_by_id(user_id) is None:
                raise _current_user_unavailable()
            conversation = await conversations.lock_normal_for_user(
                user_id,
                conversation_id,
            )
            if conversation is None:
                raise _conversation_not_found()

            existing = await messages.find_by_user_client_message_id(
                user_id,
                client_message_id,
            )
            if existing is not None:
                return await self._replay_for_existing_conversation(
                    session,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    existing=existing,
                )

            if conversation.agent_status is AgentStatus.RUNNING:
                raise _conversation_busy()
            running_count = await conversations.count_running_for_user(user_id)
            if running_count >= self._max_active_loops_per_user:
                raise _quota_exceeded()

            sequence_no = await messages.next_sequence_no_while_conversation_locked(
                user_id,
                conversation_id,
            )
            message = await messages.create_user(
                user_id,
                conversation_id,
                CreateUserMessage(
                    sequence_no=sequence_no,
                    content=content,
                    client_message_id=client_message_id,
                ),
            )
            latest_turn = await turns.get_latest_active_for_conversation(
                user_id,
                conversation_id,
            )
            turn_no = await turns.next_turn_no_while_conversation_locked(
                user_id,
                conversation_id,
            )
            turn = await turns.create_running(
                user_id,
                conversation_id,
                CreateTurn(
                    turn_no=turn_no,
                    parent_turn_id=(
                        latest_turn.id if latest_turn is not None else None
                    ),
                    request_message_id=message.id,
                    attempt_no=1,
                    is_active=True,
                    provider=self._provider_name,
                    model=self._model_name,
                    lease_owner=self._lease_owner,
                    lease_ttl_seconds=self._lease_ttl_seconds,
                ),
            )
            running = await conversations.mark_running(user_id, conversation_id)
            if running is None:
                raise _conversation_busy()
            return TurnSubmissionResult(
                conversation=running,
                active_turn_id=turn.id,
                user_message=message,
                turn=turn,
                final_message=None,
                idempotent_replay=False,
            )

    async def _resolve_integrity_error(
        self,
        *,
        user_id: int,
        conversation_id: int | None,
        client_message_id: UUID,
    ) -> TurnSubmissionResult | None:
        async with read_only_scope(self._session_factory, repeatable_read=True) as session:
            existing = await MessageRepository(session).find_by_user_client_message_id(
                user_id,
                client_message_id,
            )
            if existing is None:
                return None
            if conversation_id is None:
                return await self._replay_for_new_conversation(
                    session,
                    user_id=user_id,
                    existing=existing,
                )
            return await self._replay_for_existing_conversation(
                session,
                user_id=user_id,
                conversation_id=conversation_id,
                existing=existing,
            )

    async def _replay_for_new_conversation(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        existing: MessageRecord,
    ) -> TurnSubmissionResult:
        if (
            existing.status is not RecordStatus.NORMAL
            or existing.role is not MessageRole.USER
            or existing.sequence_no != 1
        ):
            raise _client_message_id_conflict()
        conversations = ConversationRepository(session)
        conv_with_active = await conversations.get_normal_with_active_turn(
            user_id,
            existing.conversation_id,
        )
        if conv_with_active is None:
            raise _client_message_id_conflict()
        return await self._build_replay_result(
            session,
            user_id=user_id,
            conversation=conv_with_active.conversation,
            active_turn_id=conv_with_active.active_turn_id,
            existing=existing,
        )

    async def _replay_for_existing_conversation(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        conversation_id: int,
        existing: MessageRecord,
    ) -> TurnSubmissionResult:
        if (
            existing.conversation_id != conversation_id
            or existing.status is not RecordStatus.NORMAL
            or existing.role is not MessageRole.USER
        ):
            raise _client_message_id_conflict()
        conversations = ConversationRepository(session)
        conv_with_active = await conversations.get_normal_with_active_turn(
            user_id,
            conversation_id,
        )
        if conv_with_active is None:
            raise _conversation_not_found()
        return await self._build_replay_result(
            session,
            user_id=user_id,
            conversation=conv_with_active.conversation,
            active_turn_id=conv_with_active.active_turn_id,
            existing=existing,
        )

    async def _build_replay_result(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        conversation: ConversationRecord,
        active_turn_id: int | None,
        existing: MessageRecord,
    ) -> TurnSubmissionResult:
        turns = TurnRepository(session)
        messages = MessageRepository(session)
        existing_turn = await turns.get_active_by_request_message_id(
            user_id,
            conversation.id,
            existing.id,
        )
        if existing_turn is None:
            raise _message_persistence_failed()
        final_message: MessageRecord | None = None
        if existing_turn.final_message_id is not None:
            final_message = await messages.get_normal_for_user(
                user_id,
                conversation.id,
                existing_turn.final_message_id,
            )
        return TurnSubmissionResult(
            conversation=conversation,
            active_turn_id=active_turn_id,
            user_message=existing,
            turn=existing_turn,
            final_message=final_message,
            idempotent_replay=True,
        )

    async def _best_effort_repair_launch_failure(
        self,
        *,
        user_id: int,
        conversation_id: int,
        request_message_id: int,
        turn_id: int,
        claimed_started_at: datetime | None,
    ) -> None:
        try:
            await asyncio.shield(
                self._repair_launch_failure(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    request_message_id=request_message_id,
                    turn_id=turn_id,
                    claimed_started_at=claimed_started_at,
                )
            )
        except Exception as repair_exc:
            _LOGGER.error(
                "Failed to repair turn after launcher error "
                "(conversation_id=%s, turn_id=%s, exception_type=%s)",
                conversation_id,
                turn_id,
                type(repair_exc).__name__,
            )

    async def _repair_launch_failure(
        self,
        *,
        user_id: int,
        conversation_id: int,
        request_message_id: int,
        turn_id: int,
        claimed_started_at: datetime | None,
    ) -> None:
        if claimed_started_at is None:
            return
        async with session_scope(self._session_factory) as session:
            users = UserRepository(session)
            conversations = ConversationRepository(session)
            messages = MessageRepository(session)
            turns = TurnRepository(session)
            user = await users.lock_normal_by_id(user_id)
            if user is None:
                return
            conversation = await conversations.lock_normal_for_user(
                user_id,
                conversation_id,
            )
            if (
                conversation is None
                or conversation.agent_status is not AgentStatus.RUNNING
                or conversation.agent_started_at != claimed_started_at
            ):
                return
            request_message = await messages.get_request_user_message(
                user_id,
                conversation_id,
                request_message_id,
            )
            if request_message is None:
                return
            await turns.mark_failed(
                user_id,
                conversation_id,
                turn_id,
                error_code="agent_launcher_unavailable",
                error_message="The agent loop could not be started.",
                first_token_at=None,
            )
            await conversations.mark_failed(
                user_id,
                conversation_id,
                error_code="agent_launcher_unavailable",
                error_message="The agent loop could not be started.",
            )


def _derive_title(content: str) -> str:
    cleaned = " ".join(content.split())
    return cleaned[:AUTO_CONVERSATION_TITLE_LENGTH] or DEFAULT_CONVERSATION_TITLE


_conversation_not_found = conversation_not_found
_current_user_unavailable = current_user_unavailable
_conversation_busy = conversation_busy


def _client_message_id_conflict() -> AppError:
    return AppError(
        code="client_message_id_conflict",
        message="This client_message_id is already bound to another conversation or turn.",
        http_status=HTTPStatus.CONFLICT,
    )


def _quota_exceeded() -> AppError:
    return AppError(
        code="agent_loop_quota_exceeded",
        message="The active agent loop quota has been reached.",
        http_status=HTTPStatus.TOO_MANY_REQUESTS,
    )


def _message_persistence_failed() -> AppError:
    return AppError(
        code="message_persistence_failed",
        message="The message could not be accepted.",
        http_status=HTTPStatus.SERVICE_UNAVAILABLE,
    )
