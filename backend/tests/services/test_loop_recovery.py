"""Real-PostgreSQL startup recovery and idempotency coverage."""

from __future__ import annotations

import pytest
from backend.app.agent import PersistedToolCall, ToolCallFunction
from backend.app.agent.middleware import RepositoryMessagePersistence
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateAssistantMessage,
    CreateToolMessage,
    MessageRepository,
    UserRepository,
    session_scope,
)
from backend.app.services.loop_recovery import LoopRecoveryService
from backend.tests.agent.test_agent_runner_integration import (
    create_running_loop,
    load_loop_state,
)
from backend.tests.fakes.llm import (
    FakeChatModelAdapter,
    ScriptedStreamingChatModel,
)
from backend.tests.integration.db.conftest import (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)

_DATABASE_FIXTURES = (
    clean_business_tables,
    database_engine,
    database_url,
    session_factory,
)
pytestmark = pytest.mark.asyncio


async def test_startup_recovery_repairs_only_missing_tool_result_and_is_idempotent(
    session_factory: AsyncSessionFactory,
) -> None:
    context = await create_running_loop(session_factory)
    async with session_scope(session_factory) as session:
        users = UserRepository(session)
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        assert await users.lock_normal_by_id(context.user_id) is not None
        assert (
            await conversations.lock_normal_for_user(
                context.user_id,
                context.conversation_id,
            )
            is not None
        )
        assistant = await messages.create_assistant(
            context.user_id,
            context.conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=context.request_message_id,
                tool_calls=(
                    PersistedToolCall(
                        id="call-complete",
                        function=ToolCallFunction(
                            name="echo",
                            arguments='{"value":"complete"}',
                        ),
                    ),
                    PersistedToolCall(
                        id="call-missing",
                        function=ToolCallFunction(
                            name="echo",
                            arguments='{"value":"missing"}',
                        ),
                    ),
                ),
            ),
        )
        assert assistant.id > 0
        await messages.create_tool(
            context.user_id,
            context.conversation_id,
            CreateToolMessage(
                sequence_no=3,
                request_message_id=context.request_message_id,
                tool_call_id="call-complete",
                content='{"ok":true}',
            ),
        )

    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    persistence = RepositoryMessagePersistence(session_factory, adapter)
    recovery = LoopRecoveryService(session_factory, persistence)

    assert await recovery.recover_user(context.user_id) == 1
    assert await recovery.recover_user(context.user_id) == 0

    status, messages = await load_loop_state(session_factory, context)
    assert status == "failed"
    tool_messages = [message for message in messages if message.role.value == "tool"]
    assert [message.tool_call_id for message in tool_messages] == [
        "call-complete",
        "call-missing",
    ]
    repaired = tool_messages[-1]
    assert repaired.content is not None
    assert "server_restarted" in repaired.content


async def test_startup_recovery_repairs_running_loops_for_all_users(
    session_factory: AsyncSessionFactory,
) -> None:
    first = await create_running_loop(session_factory, user_id=1)
    second = await create_running_loop(session_factory, user_id=2)
    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    recovery = LoopRecoveryService(
        session_factory,
        RepositoryMessagePersistence(session_factory, adapter),
    )

    assert await recovery.recover_all_users() == 2
    assert await recovery.recover_all_users() == 0
    first_status, _ = await load_loop_state(session_factory, first)
    second_status, _ = await load_loop_state(session_factory, second)
    assert first_status == second_status == "failed"
