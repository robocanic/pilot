"""Multi-worker lease-aware startup and periodic recovery for stale Agent Loops."""

from __future__ import annotations

import logging

from backend.app.agent import AgentExecutionContext, AgentStatus
from backend.app.agent.middleware import AgentPersistenceError, RepositoryMessagePersistence
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRecord,
    ConversationRepository,
    TurnRecord,
    TurnRepository,
    UserRepository,
    read_only_scope,
    session_scope,
)

_LOGGER = logging.getLogger(__name__)
_RECOVERY_ERROR_CODE = "server_restarted"
_RECOVERY_ERROR_MESSAGE = "The server restarted before the agent loop finished."
_RECOVERY_BATCH_SIZE = 200


class LoopRecoveryError(RuntimeError):
    """Startup or periodic loop recovery encountered an unrecoverable error."""


class LoopRecoveryService:
    """Repair expired running Turns and truly orphaned running Conversations."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        persistence: RepositoryMessagePersistence,
        *,
        batch_size: int = _RECOVERY_BATCH_SIZE,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self._session_factory = session_factory
        self._persistence = persistence
        self._batch_size = batch_size

    async def recover_user(
        self,
        user_id: int,
        *,
        include_unexpired: bool = False,
    ) -> int:
        """Fail expired running loops for one user and return the repaired count."""
        return await self._recover(user_id=user_id, include_unexpired=include_unexpired)

    async def recover_all_users(
        self,
        *,
        include_unexpired: bool = False,
    ) -> int:
        """Repair expired running loops across all users without exposing cross-tenant HTTP APIs."""
        return await self._recover(user_id=None, include_unexpired=include_unexpired)

    async def _recover(
        self,
        *,
        user_id: int | None,
        include_unexpired: bool,
    ) -> int:
        repaired = 0
        after_turn_id = 0
        while True:
            async with read_only_scope(self._session_factory) as session:
                batch = await TurnRepository(session).list_running_for_recovery_batch(
                    user_id=user_id,
                    after_id=after_turn_id,
                    limit=self._batch_size,
                    include_unexpired=include_unexpired,
                )
            if not batch:
                break
            repaired += await self._repair_running_turns(batch)
            after_turn_id = batch[-1].id
            if len(batch) < self._batch_size:
                break

        after_conversation_id = 0
        while True:
            async with read_only_scope(self._session_factory) as session:
                conv_batch = await ConversationRepository(
                    session
                ).list_running_for_recovery_batch(
                    user_id=user_id,
                    after_id=after_conversation_id,
                    limit=self._batch_size,
                )
            if not conv_batch:
                break
            repaired += await self._repair_orphan_conversations(conv_batch)
            after_conversation_id = conv_batch[-1].id
            if len(conv_batch) < self._batch_size:
                break

        return repaired

    async def _repair_running_turns(
        self,
        running_turns: tuple[TurnRecord, ...],
    ) -> int:
        repaired = 0
        for turn in running_turns:
            try:
                summary = await self._persistence.fail_and_repair(
                    AgentExecutionContext(
                        user_id=turn.user_id,
                        conversation_id=turn.conversation_id,
                        request_message_id=turn.request_message_id,
                        turn_id=turn.id,
                    ),
                    _RECOVERY_ERROR_CODE,
                    _RECOVERY_ERROR_MESSAGE,
                )
            except AgentPersistenceError as exc:
                _LOGGER.error(
                    "Loop recovery skipped inconsistent running turn "
                    "(user_id=%s, conversation_id=%s, turn_id=%s, error_code=%s)",
                    turn.user_id,
                    turn.conversation_id,
                    turn.id,
                    exc.code,
                    extra={
                        "conversation_id": turn.conversation_id,
                        "turn_id": turn.id,
                        "error_code": exc.code,
                    },
                )
                continue
            if summary is not None:
                repaired += 1
        return repaired

    async def _repair_orphan_conversations(
        self,
        orphan_conversations: tuple[ConversationRecord, ...],
    ) -> int:
        repaired = 0
        for conversation in orphan_conversations:
            async with session_scope(self._session_factory) as session:
                users = UserRepository(session)
                conversations = ConversationRepository(session)
                turns = TurnRepository(session)
                if await users.lock_normal_by_id(conversation.user_id) is None:
                    continue
                locked = await conversations.lock_normal_for_user(
                    conversation.user_id,
                    conversation.id,
                )
                if locked is None or locked.agent_status is not AgentStatus.RUNNING:
                    continue
                # Never mark a Conversation failed if any active RUNNING Turn still owns it.
                if (
                    await turns.get_running_turn_id(
                        conversation.user_id,
                        conversation.id,
                    )
                    is not None
                ):
                    continue
                updated = await conversations.mark_failed(
                    conversation.user_id,
                    conversation.id,
                    error_code=_RECOVERY_ERROR_CODE,
                    error_message=_RECOVERY_ERROR_MESSAGE,
                )
                if updated is not None:
                    repaired += 1
        return repaired
