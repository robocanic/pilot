"""Atomic user Message submission and post-commit Agent launch."""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from uuid import UUID

from backend.app.agent import (
    AgentExecutionContext,
    AgentLoopLaunchRequest,
    AgentStatus,
    BaseAgentLoopLauncher,
)
from backend.app.common.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRecord,
    ConversationRepository,
    CreateTurn,
    CreateUserMessage,
    MessageRecord,
    MessageRepository,
    TurnRecord,
    TurnRepository,
    UserRepository,
    session_scope,
)
from backend.app.schemas.common import (
    AUTO_CONVERSATION_TITLE_LENGTH,
    DEFAULT_CONVERSATION_TITLE,
)
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import IntegrityError


class MessageSubmissionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation: ConversationRecord
    user_message: MessageRecord
    turn: TurnRecord
    idempotent_replay: bool


class MessageSubmissionService:
    """Enforce lock order, idempotency, quota, commit, and launch ordering."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        launcher: BaseAgentLoopLauncher,
        *,
        max_active_loops_per_user: int,
        max_message_length: int,
        provider_name: str,
        model_name: str,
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

    async def submit(
        self,
        *,
        user_id: int,
        conversation_id: int,
        content: str,
        client_message_id: UUID,
    ) -> MessageSubmissionResult:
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

        try:
            result = await self._persist_submission(
                user_id=user_id,
                conversation_id=conversation_id,
                content=content,
                client_message_id=client_message_id,
            )
        except IntegrityError as exc:
            replay = await self._load_idempotent_replay(
                user_id=user_id,
                conversation_id=conversation_id,
                client_message_id=client_message_id,
            )
            if replay is None:
                raise _message_persistence_failed() from exc
            result = replay

        if result.idempotent_replay:
            return result

        request = AgentLoopLaunchRequest(
            context=AgentExecutionContext(
                user_id=user_id,
                conversation_id=conversation_id,
                request_message_id=result.user_message.id,
                turn_id=result.turn.id,
            )
        )
        try:
            self._launcher.start(request)
        except Exception as exc:
            await self._repair_launch_failure(
                user_id=user_id,
                conversation_id=conversation_id,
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

    async def _persist_submission(
        self,
        *,
        user_id: int,
        conversation_id: int,
        content: str,
        client_message_id: UUID,
    ) -> MessageSubmissionResult:
        async with session_scope(self._session_factory) as session:
            users = UserRepository(session)
            conversations = ConversationRepository(session)
            messages = MessageRepository(session)
            turns = TurnRepository(session)

            user = await users.lock_normal_by_id(user_id)
            if user is None:
                raise _current_user_unavailable()
            conversation = await conversations.lock_normal_for_user(
                user_id,
                conversation_id,
            )
            if conversation is None:
                raise _conversation_not_found()

            existing = await messages.find_user_by_client_message_id(
                user_id,
                conversation_id,
                client_message_id,
            )
            if existing is not None:
                current = await conversations.get_normal_for_user(
                    user_id,
                    conversation_id,
                )
                if current is None:
                    raise _conversation_not_found()
                existing_turn = await turns.get_active_by_request_message_id(
                    user_id,
                    conversation_id,
                    existing.id,
                )
                if existing_turn is None:
                    raise _message_persistence_failed()
                return MessageSubmissionResult(
                    conversation=current,
                    user_message=existing,
                    turn=existing_turn,
                    idempotent_replay=True,
                )

            if conversation.agent_status is AgentStatus.RUNNING:
                raise _conversation_busy()
            running_count = await conversations.count_running_for_user(user_id)
            if running_count >= self._max_active_loops_per_user:
                raise AppError(
                    code="agent_loop_quota_exceeded",
                    message="The active agent loop quota has been reached.",
                    http_status=HTTPStatus.TOO_MANY_REQUESTS,
                )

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
                ),
            )
            if sequence_no == 1 and conversation.title == DEFAULT_CONVERSATION_TITLE:
                await conversations.update_title(
                    user_id,
                    conversation_id,
                    title=_derive_title(content),
                )
            running = await conversations.mark_running(user_id, conversation_id)
            if running is None:
                raise _conversation_busy()
            return MessageSubmissionResult(
                conversation=running,
                user_message=message,
                turn=turn,
                idempotent_replay=False,
            )

    async def _load_idempotent_replay(
        self,
        *,
        user_id: int,
        conversation_id: int,
        client_message_id: UUID,
    ) -> MessageSubmissionResult | None:
        async with session_scope(self._session_factory) as session:
            conversations = ConversationRepository(session)
            messages = MessageRepository(session)
            turns = TurnRepository(session)
            message = await messages.find_user_by_client_message_id(
                user_id,
                conversation_id,
                client_message_id,
            )
            conversation = await conversations.get_normal_for_user(
                user_id,
                conversation_id,
            )
            if message is None or conversation is None:
                return None
            turn = await turns.get_active_by_request_message_id(
                user_id,
                conversation_id,
                message.id,
            )
            if turn is None:
                return None
            return MessageSubmissionResult(
                conversation=conversation,
                user_message=message,
                turn=turn,
                idempotent_replay=True,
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


def _message_persistence_failed() -> AppError:
    return AppError(
        code="message_persistence_failed",
        message="The message could not be accepted.",
        http_status=HTTPStatus.SERVICE_UNAVAILABLE,
    )
