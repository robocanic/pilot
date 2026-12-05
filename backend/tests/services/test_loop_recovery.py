"""Real-PostgreSQL startup recovery and idempotency coverage."""

from __future__ import annotations

import pytest
from backend.app.agent import AgentStatus, PersistedToolCall, ToolCallFunction, TurnStatus
from backend.app.agent.middleware import RepositoryMessagePersistence
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    MessageRepository,
    TurnRepository,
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
from backend.tests.support.users import ensure_test_user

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
                turn_id=context.turn_id,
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
                turn_id=context.turn_id,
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


async def test_loop_recovery_repairs_running_turns_without_scanning_messages(
    session_factory: AsyncSessionFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running_ctx = await create_running_loop(session_factory, user_id=1)
    async with session_scope(session_factory) as session:
        users = UserRepository(session)
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        assert await users.lock_normal_by_id(running_ctx.user_id) is not None
        assert (
            await conversations.lock_normal_for_user(
                running_ctx.user_id,
                running_ctx.conversation_id,
            )
            is not None
        )
        await messages.create_assistant(
            running_ctx.user_id,
            running_ctx.conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=running_ctx.request_message_id,
                turn_id=running_ctx.turn_id,
                tool_calls=(
                    PersistedToolCall(
                        id="call-unmatched-restart",
                        function=ToolCallFunction(
                            name="echo",
                            arguments='{"value":"restart"}',
                        ),
                    ),
                ),
            ),
        )

    async with session_scope(session_factory) as session:
        await ensure_test_user(session, user_id=2, display_name="Orphan User")
        conversations = ConversationRepository(session)
        orphan = await conversations.create_for_user(
            2,
            CreateConversation(title="Orphan Running Conversation"),
        )
        assert await conversations.mark_running(2, orphan.id) is not None

    async def forbid_message_scan(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("LoopRecoveryService must not scan messages")

    monkeypatch.setattr(
        MessageRepository,
        "list_normal_for_conversation",
        forbid_message_scan,
    )

    adapter = FakeChatModelAdapter(ScriptedStreamingChatModel(script=()))
    recovery = LoopRecoveryService(
        session_factory,
        RepositoryMessagePersistence(session_factory, adapter),
    )

    assert await recovery.recover_all_users() == 2
    assert await recovery.recover_all_users() == 0

    monkeypatch.undo()

    running_status, repaired_messages = await load_loop_state(
        session_factory,
        running_ctx,
    )
    assert running_status == AgentStatus.FAILED.value
    tool_messages = [m for m in repaired_messages if m.role.value == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0].tool_call_id == "call-unmatched-restart"
    assert tool_messages[0].turn_id == running_ctx.turn_id
    assert tool_messages[0].content is not None
    assert "server_restarted" in tool_messages[0].content

    async with session_scope(session_factory) as session:
        repaired_turn = await TurnRepository(session).get_normal_for_user(
            running_ctx.user_id,
            running_ctx.conversation_id,
            running_ctx.turn_id,
        )
        repaired_orphan = await ConversationRepository(session).get_normal_for_user(
            2,
            orphan.id,
        )
    assert repaired_turn is not None
    assert repaired_turn.turn_status is TurnStatus.FAILED
    assert repaired_turn.error_code == "server_restarted"
    assert repaired_turn.finished_at is not None
    assert repaired_orphan is not None
    assert repaired_orphan.agent_status is AgentStatus.FAILED
    assert repaired_orphan.last_error_code == "server_restarted"
