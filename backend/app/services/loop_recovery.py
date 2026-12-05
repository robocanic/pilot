"""Idempotent startup repair for Agent Loops lost on process restart."""

from backend.app.agent import (
    AgentExecutionContext,
    AgentStatus,
    BaseMessagePersistence,
)
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRecord,
    ConversationRepository,
    TurnRecord,
    TurnRepository,
    UserRepository,
    session_scope,
)

_RECOVERY_ERROR_CODE = "server_restarted"
_RECOVERY_ERROR_MESSAGE = "The server restarted before the Agent Loop completed."


class LoopRecoveryError(RuntimeError):
    """Stable startup failure for inconsistent stale-loop history."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LoopRecoveryService:
    """Repair stale running Turns and orphan Conversations during lifespan startup."""

    def __init__(
        self,
        session_factory: AsyncSessionFactory,
        persistence: BaseMessagePersistence,
    ) -> None:
        self._session_factory = session_factory
        self._persistence = persistence

    async def recover_user(self, user_id: int) -> int:
        """Fail all stale loops for a user and return the repaired count."""
        async with session_scope(self._session_factory) as session:
            running_turns = await TurnRepository(session).list_running_for_recovery(
                user_id
            )
        repaired = await self._repair_running_turns(running_turns)
        async with session_scope(self._session_factory) as session:
            orphan_conversations = await ConversationRepository(
                session
            ).list_running_for_recovery(user_id)
        repaired += await self._repair_orphan_conversations(orphan_conversations)
        return repaired

    async def recover_all_users(self) -> int:
        """Repair all users without exposing a cross-tenant HTTP operation."""
        async with session_scope(self._session_factory) as session:
            running_turns = await TurnRepository(session).list_all_running_for_recovery()
        repaired = await self._repair_running_turns(running_turns)
        async with session_scope(self._session_factory) as session:
            orphan_conversations = await ConversationRepository(
                session
            ).list_all_running_for_recovery()
        repaired += await self._repair_orphan_conversations(orphan_conversations)
        return repaired

    async def _repair_running_turns(
        self,
        running_turns: tuple[TurnRecord, ...],
    ) -> int:
        repaired = 0
        for turn in running_turns:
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
                if await users.lock_normal_by_id(conversation.user_id) is None:
                    continue
                locked = await conversations.lock_normal_for_user(
                    conversation.user_id,
                    conversation.id,
                )
                if locked is None or locked.agent_status is not AgentStatus.RUNNING:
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
