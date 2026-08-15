"""Repository, constraints, isolation, and soft-deletion tests."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest
from backend.app.agent import (
    MessageRole,
    PersistedToolCall,
    ProviderState,
    ToolCallFunction,
)
from backend.app.db import (
    AsyncSessionFactory,
    ConversationCursor,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateUserMessage,
    Message,
    MessageRepository,
    RecordStatus,
    User,
    UserRepository,
)
from backend.app.db.entities import EmailUnavailable
from backend.tests.support.users import ensure_test_user
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.asyncio


async def test_user_repository_registration_lookup_reuse_and_hash_cas(
    db_session: AsyncSession,
) -> None:
    users = UserRepository(db_session)
    original_hash = SecretStr("$argon2id$v=19$m=19456,t=2,p=1$original")
    replacement_hash = SecretStr("$argon2id$v=19$m=19456,t=2,p=1$replacement")
    async with db_session.begin():
        created = await users.create_registered_user(
            normalized_email="User@example.com",
            display_name="Registered User",
            password_hash=original_hash,
        )

    by_id = await users.get_normal_by_id(created.id)
    by_email = await users.get_normal_by_normalized_email("user@EXAMPLE.COM")
    assert by_id is not None
    assert by_email is not None
    assert by_email.id == created.id
    assert by_id.password_hash is not None
    assert by_id.password_hash.get_secret_value() == original_hash.get_secret_value()
    assert original_hash.get_secret_value() not in repr(by_id)
    await db_session.rollback()

    with pytest.raises(EmailUnavailable):
        async with db_session.begin():
            await users.create_registered_user(
                normalized_email="USER@example.com",
                display_name="Duplicate",
                password_hash=original_hash,
            )

    async with db_session.begin():
        assert not await users.compare_and_swap_password_hash(
            user_id=created.id,
            expected_hash=SecretStr("different"),
            replacement_hash=replacement_hash,
        )
        assert await users.compare_and_swap_password_hash(
            user_id=created.id,
            expected_hash=original_hash,
            replacement_hash=replacement_hash,
        )

    changed = await users.get_normal_by_id(created.id)
    assert changed is not None
    assert changed.password_hash is not None
    assert changed.password_hash.get_secret_value() == replacement_hash.get_secret_value()
    await db_session.rollback()

    async with db_session.begin():
        await db_session.execute(
            update(User).where(User.id == created.id).values(status=RecordStatus.DELETED)
        )
        replacement_user = await users.create_registered_user(
            normalized_email="user@example.com",
            display_name="Replacement User",
            password_hash=original_hash,
        )
    assert replacement_user.id != created.id


async def test_password_hash_is_available_as_masked_secret_on_user_record(
    db_session: AsyncSession,
) -> None:
    users = UserRepository(db_session)
    async with db_session.begin():
        created = await users.create_registered_user(
            normalized_email="private@example.com",
            display_name="Private",
            password_hash=SecretStr("$argon2id$private-value"),
        )
    loaded = await users.get_normal_by_id(created.id)
    assert loaded is not None
    assert loaded.password_hash is not None
    assert loaded.password_hash.get_secret_value() == "$argon2id$private-value"
    assert "$argon2id$private-value" not in repr(loaded)


async def test_multiple_legacy_null_email_users_are_allowed(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        first = User(display_name="Legacy One")
        second = User(display_name="Legacy Two")
        db_session.add_all((first, second))
        await db_session.flush()

    assert first.email is None
    assert second.email is None


async def test_concurrent_case_insensitive_registration_has_one_winner(
    session_factory: AsyncSessionFactory,
) -> None:
    first_flushed = asyncio.Event()
    second_started = asyncio.Event()
    allow_first_commit = asyncio.Event()
    password_hash = SecretStr("$argon2id$concurrency")

    async def create_first() -> int:
        async with session_factory() as session:
            async with session.begin():
                user = await UserRepository(session).create_registered_user(
                    normalized_email="Race@Example.com",
                    display_name="First",
                    password_hash=password_hash,
                )
                first_flushed.set()
                await allow_first_commit.wait()
                return user.id

    async def create_second() -> None:
        await first_flushed.wait()
        async with session_factory() as session:
            with pytest.raises(EmailUnavailable):
                async with session.begin():
                    second_started.set()
                    await UserRepository(session).create_registered_user(
                        normalized_email="race@example.COM",
                        display_name="Second",
                        password_hash=password_hash,
                    )

    first_task = asyncio.create_task(create_first())
    second_task = asyncio.create_task(create_second())
    await second_started.wait()
    allow_first_commit.set()
    first_id, _ = await asyncio.gather(first_task, second_task)

    async with session_factory() as session:
        winner = await UserRepository(session).get_normal_by_normalized_email("RACE@example.com")
    assert winner is not None
    assert winner.id == first_id


async def _create_user_and_conversation(
    session: AsyncSession,
    *,
    user_id: int = 1,
    title: str = "Conversation",
) -> int:
    conversations = ConversationRepository(session)
    await ensure_test_user(
        session,
        user_id=user_id,
        display_name=f"User {user_id}",
    )
    conversation = await conversations.create_for_user(
        user_id,
        CreateConversation(title=title),
    )
    return conversation.id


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
        await ensure_test_user(db_session, user_id=2, display_name="Other")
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
    assert (
        await messages.find_user_by_client_message_id(
            2,
            conversation_id,
            client_message_id,
        )
        is None
    )
    assert (
        await messages.get_request_user_message(
            1,
            conversation_id,
            user_message.id,
        )
        == user_message
    )
    assert (
        await messages.get_request_user_message(
            1,
            conversation_id,
            assistant.id,
        )
        is None
    )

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
    assert (
        await messages.list_normal_for_conversation(
            1,
            conversation_id,
            sequence_cursor=None,
            limit=20,
        )
        == ()
    )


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
