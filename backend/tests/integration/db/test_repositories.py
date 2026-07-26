"""Repository, constraints, isolation, and soft-deletion tests."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from backend.app.agent import (
    MessageRole,
    PersistedToolCall,
    ProviderState,
    ToolCallFunction,
)
from backend.app.db import (
    ConversationCursor,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateUserMessage,
    Message,
    MessageRepository,
    User,
    UserRepository,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.asyncio


async def _create_user_and_conversation(
    session: AsyncSession,
    *,
    user_id: int = 1,
    title: str = "Conversation",
) -> int:
    users = UserRepository(session)
    conversations = ConversationRepository(session)
    await users.ensure_dev_user(user_id=user_id, display_name=f"User {user_id}")
    conversation = await conversations.create_for_user(
        user_id,
        CreateConversation(title=title),
    )
    return conversation.id


async def test_dev_user_initialization_is_idempotent_and_advances_identity(
    db_session: AsyncSession,
) -> None:
    users = UserRepository(db_session)
    async with db_session.begin():
        first = await users.ensure_dev_user(user_id=40, display_name="First")
        second = await users.ensure_dev_user(user_id=40, display_name="Updated")
        generated_conversation_user = await users.ensure_dev_user(
            user_id=41,
            display_name="Next",
        )
        generated = User(display_name="Generated")
        db_session.add(generated)
        await db_session.flush()

    assert first.id == second.id == 40
    assert second.display_name == "Updated"
    assert generated_conversation_user.id == 41
    assert generated.id > 41


async def test_tenant_isolation_cursor_and_updated_at(
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    async with db_session.begin():
        first_id = await _create_user_and_conversation(
            db_session,
            user_id=1,
            title="First",
        )
        second = await conversations.create_for_user(
            1,
            CreateConversation(title="Second"),
        )
        await UserRepository(db_session).ensure_dev_user(user_id=2, display_name="Other")
        other = await conversations.create_for_user(
            2,
            CreateConversation(title="Other"),
        )

    assert await conversations.get_normal_for_user(1, other.id) is None
    before = await conversations.get_normal_for_user(1, first_id)
    assert before is not None
    await db_session.rollback()

    async with db_session.begin():
        changed = await conversations.update_title(1, first_id, title="Renamed")
    assert changed is not None
    assert changed.updated_at > before.updated_at

    first_page = await conversations.list_normal_for_user(1, cursor=None, limit=1)
    assert len(first_page) == 1
    cursor = ConversationCursor(
        updated_at=first_page[0].updated_at,
        id=first_page[0].id,
    )
    second_page = await conversations.list_normal_for_user(1, cursor=cursor, limit=5)
    assert {record.id for record in (*first_page, *second_page)} == {
        first_id,
        second.id,
    }


async def test_conversation_state_transitions_and_running_delete_guard(
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        running = await conversations.mark_running(1, conversation_id)
        refused_delete = await conversations.soft_delete_with_messages(1, conversation_id)
    assert running is not None
    assert refused_delete is None
    assert await conversations.count_running_for_user(1) == 1
    await db_session.rollback()

    async with db_session.begin():
        failed = await conversations.mark_failed(
            1,
            conversation_id,
            error_code="provider_unavailable",
            error_message="Provider is unavailable.",
        )
    assert failed is not None
    assert failed.last_error_code == "provider_unavailable"

    async with db_session.begin():
        running_again = await conversations.mark_running(1, conversation_id)
        idle = await conversations.mark_idle(1, conversation_id)
    assert running_again is not None
    assert idle is not None
    assert idle.last_error_code is None
    assert idle.agent_finished_at is not None


async def test_message_order_idempotency_unmatched_tool_calls_and_soft_delete(
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    client_message_id = uuid4()
    tool_call = PersistedToolCall(
        id="call_1",
        function=ToolCallFunction(name="lookup", arguments='{"q":"x"}'),
    )

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        await UserRepository(db_session).lock_normal_by_id(1)
        await conversations.lock_normal_for_user(1, conversation_id)
        user_message = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(
                sequence_no=await messages.next_sequence_no_while_conversation_locked(
                    1,
                    conversation_id,
                ),
                content="hello",
                client_message_id=client_message_id,
            ),
        )
        assistant = await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=await messages.next_sequence_no_while_conversation_locked(
                    1,
                    conversation_id,
                ),
                request_message_id=user_message.id,
                tool_calls=(tool_call,),
                provider_state=ProviderState({"continuation": "private"}),
            ),
        )

    duplicate = await messages.find_user_by_client_message_id(
        1,
        conversation_id,
        client_message_id,
    )
    assert duplicate == user_message
    assert await messages.find_user_by_client_message_id(
        2,
        conversation_id,
        client_message_id,
    ) is None
    assert await messages.get_request_user_message(
        1,
        conversation_id,
        user_message.id,
    ) == user_message
    assert await messages.get_request_user_message(
        1,
        conversation_id,
        assistant.id,
    ) is None

    unmatched = await messages.find_unmatched_tool_calls(1, conversation_id)
    assert len(unmatched) == 1
    assert unmatched[0].tool_call == tool_call
    await db_session.rollback()

    async with db_session.begin():
        await UserRepository(db_session).lock_normal_by_id(1)
        await conversations.lock_normal_for_user(1, conversation_id)
        tool_message = await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=await messages.next_sequence_no_while_conversation_locked(
                    1,
                    conversation_id,
                ),
                request_message_id=user_message.id,
                tool_call_id=tool_call.id,
                content='{"ok":true}',
            ),
        )

    assert await messages.find_unmatched_tool_calls(1, conversation_id) == ()
    listed = await messages.list_normal_for_conversation(
        1,
        conversation_id,
        sequence_cursor=1,
        limit=20,
    )
    assert [message.id for message in listed] == [assistant.id, tool_message.id]
    assert listed[0].provider_state is not None

    conversation_before_delete = await conversations.get_normal_for_user(1, conversation_id)
    assert conversation_before_delete is not None
    await db_session.rollback()
    async with db_session.begin():
        deleted = await conversations.soft_delete_with_messages(1, conversation_id)
    assert deleted is not None
    assert deleted.updated_at > conversation_before_delete.updated_at
    assert await conversations.get_normal_for_user(1, conversation_id) is None
    assert await messages.list_normal_for_conversation(
        1,
        conversation_id,
        sequence_cursor=None,
        limit=20,
    ) == ()


async def test_database_rejects_duplicate_client_and_tool_call_ids(
    db_session: AsyncSession,
) -> None:
    messages = MessageRepository(db_session)
    conversations = ConversationRepository(db_session)
    client_id = UUID("00000000-0000-0000-0000-000000000001")

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        first = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=1, content="one", client_message_id=client_id),
        )
        await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=first.id,
                tool_calls=(
                    PersistedToolCall(
                        id="same_call",
                        function=ToolCallFunction(name="tool", arguments="{}"),
                    ),
                ),
            ),
        )
        await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=3,
                request_message_id=first.id,
                tool_call_id="same_call",
                content="first",
            ),
        )

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await messages.create_user(
                1,
                conversation_id,
                CreateUserMessage(
                    sequence_no=4,
                    content="duplicate",
                    client_message_id=client_id,
                ),
            )

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await messages.create_tool(
                1,
                conversation_id,
                CreateToolMessage(
                    sequence_no=4,
                    request_message_id=first.id,
                    tool_call_id="same_call",
                    content="duplicate",
                ),
            )

    assert await conversations.get_normal_for_user(1, conversation_id) is not None


async def test_database_rejects_invalid_role_shape_and_duplicate_sequence(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            db_session.add(
                Message(
                    user_id=1,
                    conversation_id=conversation_id,
                    sequence_no=1,
                    role=MessageRole.USER,
                    content=None,
                    client_message_id=uuid4(),
                    message_metadata={},
                )
            )
            await db_session.flush()

    messages = MessageRepository(db_session)
    async with db_session.begin():
        request = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(
                sequence_no=1,
                content="valid",
                client_message_id=uuid4(),
            ),
        )

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            db_session.add(
                Message(
                    user_id=1,
                    conversation_id=conversation_id,
                    sequence_no=2,
                    role=MessageRole.ASSISTANT,
                    content="missing request",
                    message_metadata={},
                )
            )
            await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            db_session.add(
                Message(
                    user_id=1,
                    conversation_id=conversation_id,
                    sequence_no=2,
                    role=MessageRole.TOOL,
                    content="invalid private state",
                    tool_call_id="call_invalid",
                    request_message_id=request.id,
                    provider_state={"forbidden": True},
                    message_metadata={},
                )
            )
            await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            db_session.add(
                Message(
                    user_id=1,
                    conversation_id=conversation_id,
                    sequence_no=2,
                    role=MessageRole.ASSISTANT,
                    content=None,
                    tool_calls=[],
                    request_message_id=request.id,
                    message_metadata={},
                )
            )
            await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await messages.create_user(
                1,
                conversation_id,
                CreateUserMessage(
                    sequence_no=1,
                    content="duplicate sequence",
                    client_message_id=uuid4(),
                ),
            )
