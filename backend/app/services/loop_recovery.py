"""Idempotent startup repair for Agent Loops lost on process restart."""

from backend.app.agent import (
    AgentExecutionContext,
    BaseMessagePersistence,
    MessageRole,
)
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    MessageRepository,
    session_scope,
)


class LoopRecoveryError(RuntimeError):
    """Stable startup failure for inconsistent stale-loop history."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LoopRecoveryService:
    """Repair stale running Conversations during lifespan startup."""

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
            running = await ConversationRepository(session).list_running_for_recovery(user_id)
        repaired = 0
        for conversation in running:
            request_message_id = await self._latest_request_message_id(
                user_id,
                conversation.id,
            )
            await self._persistence.fail_and_repair(
                AgentExecutionContext(
                    user_id=user_id,
                    conversation_id=conversation.id,
                    request_message_id=request_message_id,
                ),
                "server_restarted",
                "The server restarted before the Agent Loop completed.",
            )
            repaired += 1
        return repaired

    async def recover_all_users(self) -> int:
        """Repair all users without exposing a cross-tenant HTTP operation."""
        async with session_scope(self._session_factory) as session:
            running = await ConversationRepository(session).list_all_running_for_recovery()
        repaired = 0
        for conversation in running:
            request_message_id = await self._latest_request_message_id(
                conversation.user_id,
                conversation.id,
            )
            await self._persistence.fail_and_repair(
                AgentExecutionContext(
                    user_id=conversation.user_id,
                    conversation_id=conversation.id,
                    request_message_id=request_message_id,
                ),
                "server_restarted",
                "The server restarted before the Agent Loop completed.",
            )
            repaired += 1
        return repaired

    async def _latest_request_message_id(
        self,
        user_id: int,
        conversation_id: int,
    ) -> int:
        async with session_scope(self._session_factory) as session:
            repository = MessageRepository(session)
            cursor: int | None = None
            latest_user_id: int | None = None
            while True:
                page = await repository.list_normal_for_conversation(
                    user_id,
                    conversation_id,
                    sequence_cursor=cursor,
                    limit=1_000,
                )
                for message in page:
                    if message.role is MessageRole.USER:
                        latest_user_id = message.id
                if len(page) < 1_000:
                    break
                cursor = page[-1].sequence_no
        if latest_user_id is None:
            raise LoopRecoveryError(
                "recovery_request_message_missing",
                "A stale Agent Loop has no triggering user message.",
            )
        return latest_user_id
