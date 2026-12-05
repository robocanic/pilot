"""Repository, constraints, isolation, and soft-deletion tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from backend.app.agent import (
    AgentStatus,
    MessageRole,
    PersistedToolCall,
    ProviderState,
    ToolCallFunction,
    TurnStatus,
    TurnStreamState,
    TurnUsage,
)
from backend.app.db import (
    AsyncSessionFactory,
    Conversation,
    ConversationCursor,
    ConversationRepository,
    ConversationWithActiveTurn,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateTurn,
    CreateUserMessage,
    Message,
    MessageRepository,
    RecordStatus,
    Turn,
    TurnRepository,
    User,
    UserRepository,
)
from backend.app.db.entities import EmailUnavailable
from backend.tests.support.users import ensure_test_user
from pydantic import SecretStr
from sqlalchemy import event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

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
    turns = TurnRepository(db_session)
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
        turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=await turns.next_turn_no_while_conversation_locked(
                    1,
                    conversation_id,
                ),
                parent_turn_id=None,
                request_message_id=user_message.id,
                provider="openai",
                model="gpt-4o-mini",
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
                turn_id=turn.id,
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

    unmatched = await messages.find_unmatched_tool_calls(
        1,
        conversation_id,
        turn_id=turn.id,
    )
    assert len(unmatched) == 1
    assert unmatched[0].turn_id == turn.id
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
                turn_id=turn.id,
                tool_call_id=tool_call.id,
                content='{"ok":true}',
            ),
        )

    assert await messages.find_unmatched_tool_calls(1, conversation_id, turn_id=turn.id) == ()
    listed = await messages.list_normal_for_conversation(
        1,
        conversation_id,
        sequence_cursor=1,
        limit=20,
    )
    assert [message.id for message in listed] == [assistant.id, tool_message.id]
    assert listed[0].turn_id == turn.id
    assert listed[1].turn_id == turn.id
    assert listed[0].provider_state is not None

    conversation_before_delete = await conversations.get_normal_for_user(1, conversation_id)
    assert conversation_before_delete is not None
    await db_session.rollback()
    async with db_session.begin():
        # Deleting while a Turn is still RUNNING must be refused even if Conversation is IDLE.
        assert await conversations.soft_delete_with_messages(1, conversation_id) is None
        await turns.mark_completed(
            1,
            conversation_id,
            turn.id,
            final_message_id=assistant.id,
            first_token_at=None,
        )
        deleted = await conversations.soft_delete_with_messages(1, conversation_id)
    assert deleted is not None
    assert deleted.updated_at > conversation_before_delete.updated_at
    assert await conversations.get_normal_for_user(1, conversation_id) is None
    assert await turns.get_normal_for_user(1, conversation_id, turn.id) is None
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
    turns = TurnRepository(db_session)
    client_id = UUID("00000000-0000-0000-0000-000000000001")

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        first = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=1, content="one", client_message_id=client_id),
        )
        turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=first.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=first.id,
                turn_id=turn.id,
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
                turn_id=turn.id,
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
                    turn_id=turn.id,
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
    turns = TurnRepository(db_session)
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
        turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=request.id,
                provider="openai",
                model="gpt-4o-mini",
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
                    turn_id=turn.id,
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
                    content="missing turn",
                    request_message_id=request.id,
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
                    turn_id=turn.id,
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
                    turn_id=turn.id,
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


async def test_turn_repository_preserves_failed_history_accumulates_usage_and_keeps_first_token_at(
    db_session: AsyncSession,
) -> None:
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)
    first_token_1 = datetime(2026, 12, 5, 10, 0, 1, tzinfo=UTC)
    first_token_2 = datetime(2026, 12, 5, 10, 0, 5, tzinfo=UTC)
    first_token_3 = datetime(2026, 12, 5, 10, 0, 9, tzinfo=UTC)

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        user_1 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=1, content="turn 1", client_message_id=uuid4()),
        )
        turn_1 = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=await turns.next_turn_no_while_conversation_locked(1, conversation_id),
                parent_turn_id=None,
                request_message_id=user_1.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        turn_1_after_model = await turns.record_model_step(
            1,
            conversation_id,
            turn_1.id,
            first_token_at=None,
            step_usage=None,
        )
        assert turn_1_after_model is not None
        turn_1_after_tool = await turns.increment_tool_calls(
            1,
            conversation_id,
            turn_1.id,
            delta=1,
        )
        assert turn_1_after_tool is not None
        failed_turn_1 = await turns.mark_failed(
            1,
            conversation_id,
            turn_1.id,
            error_code="agent_execution_failed",
            error_message="Execution failed.",
            first_token_at=None,
        )

    assert failed_turn_1 is not None
    assert failed_turn_1.turn_no == 1
    assert failed_turn_1.turn_status is TurnStatus.FAILED
    assert failed_turn_1.error_code == "agent_execution_failed"
    assert failed_turn_1.error_message == "Execution failed."
    assert failed_turn_1.finished_at is not None
    assert failed_turn_1.model_calls == 1
    assert failed_turn_1.tool_calls == 1
    assert failed_turn_1.usage is None

    async with db_session.begin():
        user_2 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=2, content="turn 2", client_message_id=uuid4()),
        )
        assert await messages.get_latest_user_message_id(1, conversation_id) == user_2.id
        turn_2 = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=await turns.next_turn_no_while_conversation_locked(1, conversation_id),
                parent_turn_id=failed_turn_1.id,
                request_message_id=user_2.id,
                provider="openai",
                model="gpt-4o",
            ),
        )
        assert await turns.list_running_for_recovery(1) == (turn_2,)
        assert await turns.list_all_running_for_recovery() == (turn_2,)

        after_step_1 = await turns.record_model_step(
            1,
            conversation_id,
            turn_2.id,
            first_token_at=first_token_1,
            step_usage=None,
        )
        assert after_step_1 is not None
        assert after_step_1.model_calls == 1
        assert after_step_1.first_token_at == first_token_1
        assert after_step_1.usage is None

        after_step_2 = await turns.record_model_step(
            1,
            conversation_id,
            turn_2.id,
            first_token_at=first_token_2,
            step_usage=TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15),
        )
        assert after_step_2 is not None
        assert after_step_2.model_calls == 2
        assert after_step_2.first_token_at == first_token_1
        assert after_step_2.usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)

        final_assistant = await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=3,
                request_message_id=user_2.id,
                turn_id=turn_2.id,
                content="done",
            ),
        )
        completed_turn_2 = await turns.mark_completed(
            1,
            conversation_id,
            turn_2.id,
            final_message_id=final_assistant.id,
            first_token_at=first_token_3,
        )

    assert completed_turn_2 is not None
    assert completed_turn_2.turn_no == 2
    assert completed_turn_2.parent_turn_id == failed_turn_1.id
    assert completed_turn_2.turn_status is TurnStatus.COMPLETED
    assert completed_turn_2.final_message_id == final_assistant.id
    assert completed_turn_2.first_token_at == first_token_1
    assert completed_turn_2.finished_at is not None
    assert completed_turn_2.error_code is None
    assert completed_turn_2.error_message is None
    assert completed_turn_2.model_calls == 2
    assert completed_turn_2.usage == TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15)

    reloaded_turn_1 = await turns.get_normal_for_user(1, conversation_id, failed_turn_1.id)
    assert reloaded_turn_1 == failed_turn_1
    assert await turns.get_normal_for_user(2, conversation_id, completed_turn_2.id) is None
    assert await turns.get_latest_active_for_conversation(1, conversation_id) == completed_turn_2
    assert (
        await turns.get_active_by_request_message_id(1, conversation_id, user_1.id)
        == failed_turn_1
    )
    assert (
        await turns.get_active_by_request_message_id(1, conversation_id, user_2.id)
        == completed_turn_2
    )
    assert await turns.list_active_for_conversation(1, conversation_id) == (
        failed_turn_1,
        completed_turn_2,
    )
    assert await turns.list_running_for_recovery(1) == ()
    assert await turns.list_all_running_for_recovery() == ()

    # Terminal turns cannot be overwritten.
    await db_session.rollback()
    async with db_session.begin():
        assert (
            await turns.mark_failed(
                1,
                conversation_id,
                completed_turn_2.id,
                error_code="should_not_apply",
                error_message="nope",
                first_token_at=None,
            )
            is None
        )
        # Also verify multi-step non-null token accumulation on a fresh Turn 3.
        user_3 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=4, content="turn 3", client_message_id=uuid4()),
        )
        turn_3 = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=await turns.next_turn_no_while_conversation_locked(1, conversation_id),
                parent_turn_id=completed_turn_2.id,
                request_message_id=user_3.id,
                provider="openai",
                model="gpt-4o",
            ),
        )
        await turns.record_model_step(
            1,
            conversation_id,
            turn_3.id,
            first_token_at=None,
            step_usage=TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15),
        )
        accumulated = await turns.record_model_step(
            1,
            conversation_id,
            turn_3.id,
            first_token_at=first_token_2,
            step_usage=TurnUsage(input_tokens=20, output_tokens=7, total_tokens=27),
        )
    assert accumulated is not None
    assert accumulated.model_calls == 2
    assert accumulated.first_token_at == first_token_2
    assert accumulated.usage == TurnUsage(input_tokens=30, output_tokens=12, total_tokens=42)


async def test_turn_partial_unique_indexes_and_per_turn_tool_call_uniqueness(
    db_session: AsyncSession,
) -> None:
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)
    tool_call = PersistedToolCall(
        id="call_1",
        function=ToolCallFunction(name="echo", arguments='{"text":"hi"}'),
    )

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        user_1 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=1, content="first", client_message_id=uuid4()),
        )
        user_2 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=2, content="second", client_message_id=uuid4()),
        )
        turn_1 = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=user_1.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )

    # Partial unique index: at most one running Turn per conversation.
    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await turns.create_running(
                1,
                conversation_id,
                CreateTurn(
                    turn_no=2,
                    parent_turn_id=turn_1.id,
                    request_message_id=user_2.id,
                    provider="openai",
                    model="gpt-4o-mini",
                ),
            )

    async with db_session.begin():
        assistant_1 = await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=3,
                request_message_id=user_1.id,
                turn_id=turn_1.id,
                tool_calls=(tool_call,),
            ),
        )
        await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=4,
                request_message_id=user_1.id,
                turn_id=turn_1.id,
                tool_call_id="call_1",
                content='{"turn":1}',
            ),
        )
        await turns.mark_completed(
            1,
            conversation_id,
            turn_1.id,
            final_message_id=assistant_1.id,
            first_token_at=None,
        )

    # Partial unique index: at most one active Turn per request_message_id.
    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await turns.create_running(
                1,
                conversation_id,
                CreateTurn(
                    turn_no=2,
                    parent_turn_id=None,
                    request_message_id=user_1.id,
                    attempt_no=2,
                    is_active=True,
                    provider="openai",
                    model="gpt-4o-mini",
                ),
            )

    # Second Turn reusing tool_call_id="call_1" in the same conversation succeeds.
    async with db_session.begin():
        turn_2 = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=2,
                parent_turn_id=turn_1.id,
                request_message_id=user_2.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=5,
                request_message_id=user_2.id,
                turn_id=turn_2.id,
                tool_calls=(tool_call,),
            ),
        )

    # Unmatched lookup is per-turn: turn_1's call_1 does not hide turn_2's unmatched call_1.
    unmatched = await messages.find_unmatched_tool_calls(1, conversation_id, turn_id=turn_2.id)
    assert len(unmatched) == 1
    assert unmatched[0].turn_id == turn_2.id
    assert unmatched[0].tool_call.id == "call_1"
    await db_session.rollback()

    async with db_session.begin():
        await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=6,
                request_message_id=user_2.id,
                turn_id=turn_2.id,
                tool_call_id="call_1",
                content='{"turn":2}',
            ),
        )
    assert await messages.find_unmatched_tool_calls(1, conversation_id, turn_id=turn_2.id) == ()
    await db_session.rollback()

    # Duplicate tool_call_id inside the SAME Turn raises IntegrityError.
    with pytest.raises(IntegrityError):
        async with db_session.begin():
            await messages.create_tool(
                1,
                conversation_id,
                CreateToolMessage(
                    sequence_no=7,
                    request_message_id=user_2.id,
                    turn_id=turn_2.id,
                    tool_call_id="call_1",
                    content='{"duplicate":true}',
                ),
            )


async def test_list_active_context_window_excludes_inactive_turns_future_seqs_and_expands_tool_group(
    db_session: AsyncSession,
) -> None:
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)
    call_old = PersistedToolCall(
        id="call_old",
        function=ToolCallFunction(name="old_tool", arguments="{}"),
    )
    call_a = PersistedToolCall(
        id="call_a",
        function=ToolCallFunction(name="lookup", arguments='{"k":"a"}'),
    )
    call_b = PersistedToolCall(
        id="call_b",
        function=ToolCallFunction(name="lookup", arguments='{"k":"b"}'),
    )

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        user_1 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=1, content="first request", client_message_id=uuid4()),
        )
        # Inactive Turn (is_active=False) whose messages must be excluded.
        inactive_turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=user_1.id,
                attempt_no=1,
                is_active=False,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=user_1.id,
                turn_id=inactive_turn.id,
                tool_calls=(call_old,),
            ),
        )
        await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=3,
                request_message_id=user_1.id,
                turn_id=inactive_turn.id,
                tool_call_id="call_old",
                content='{"old":true}',
            ),
        )
        inactive_final = await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=4,
                request_message_id=user_1.id,
                turn_id=inactive_turn.id,
                content="inactive final",
            ),
        )
        await turns.mark_completed(
            1,
            conversation_id,
            inactive_turn.id,
            final_message_id=inactive_final.id,
            first_token_at=None,
        )

        # Active Turn (attempt_no=2, is_active=True) with assistant + 2 tool messages.
        active_turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=2,
                parent_turn_id=None,
                request_message_id=user_1.id,
                attempt_no=2,
                is_active=True,
                provider="openai",
                model="gpt-4o",
            ),
        )
        await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=5,
                request_message_id=user_1.id,
                turn_id=active_turn.id,
                tool_calls=(call_a, call_b),
            ),
        )
        await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=6,
                request_message_id=user_1.id,
                turn_id=active_turn.id,
                tool_call_id="call_a",
                content='{"a":1}',
            ),
        )
        await messages.create_tool(
            1,
            conversation_id,
            CreateToolMessage(
                sequence_no=7,
                request_message_id=user_1.id,
                turn_id=active_turn.id,
                tool_call_id="call_b",
                content='{"b":2}',
            ),
        )
        active_final = await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=8,
                request_message_id=user_1.id,
                turn_id=active_turn.id,
                content="active final",
            ),
        )
        await turns.mark_completed(
            1,
            conversation_id,
            active_turn.id,
            final_message_id=active_final.id,
            first_token_at=None,
        )

        user_2 = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=9, content="second request", client_message_id=uuid4()),
        )
        # Future Turn message beyond max_sequence_no=9.
        future_turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=3,
                parent_turn_id=active_turn.id,
                request_message_id=user_2.id,
                provider="openai",
                model="gpt-4o",
            ),
        )
        await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=10,
                request_message_id=user_2.id,
                turn_id=future_turn.id,
                content="future assistant",
            ),
        )

    # Tail window of 3 lands on seq 7 (tool call_b) and must expand backward to seq 5 + seq 6.
    boundary_window = await messages.list_active_context_window(
        1,
        conversation_id,
        max_sequence_no=user_2.sequence_no,
        message_limit=3,
    )
    assert [msg.sequence_no for msg in boundary_window] == [5, 6, 7, 8, 9]
    assert boundary_window[0].role is MessageRole.ASSISTANT
    assert boundary_window[1].role is MessageRole.TOOL
    assert boundary_window[2].role is MessageRole.TOOL

    # Wide window excludes inactive turn (2,3,4) and future message (10).
    full_window = await messages.list_active_context_window(
        1,
        conversation_id,
        max_sequence_no=user_2.sequence_no,
        message_limit=20,
    )
    assert [msg.sequence_no for msg in full_window] == [1, 5, 6, 7, 8, 9]


async def test_soft_delete_conversation_marks_turns_and_messages_deleted(
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)

    async with db_session.begin():
        conversation_id = await _create_user_and_conversation(db_session)
        await conversations.mark_running(1, conversation_id)
        user_message = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(sequence_no=1, content="hello", client_message_id=uuid4()),
        )
        turn = await turns.create_running(
            1,
            conversation_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=user_message.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        assert await conversations.soft_delete_with_messages(1, conversation_id) is None
        assistant = await messages.create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=user_message.id,
                turn_id=turn.id,
                content="hi",
            ),
        )
        await turns.mark_completed(
            1,
            conversation_id,
            turn.id,
            final_message_id=assistant.id,
            first_token_at=None,
        )
        await conversations.mark_idle(1, conversation_id)

    assert await turns.get_normal_for_user(1, conversation_id, turn.id) is not None
    await db_session.rollback()

    async with db_session.begin():
        deleted = await conversations.soft_delete_with_messages(1, conversation_id)
    assert deleted is not None

    assert await conversations.get_normal_for_user(1, conversation_id) is None
    assert await turns.get_normal_for_user(1, conversation_id, turn.id) is None
    assert await turns.list_active_for_conversation(1, conversation_id) == ()
    assert (
        await messages.list_normal_for_conversation(
            1,
            conversation_id,
            sequence_cursor=None,
            limit=20,
        )
        == ()
    )

    turn_statuses = (
        await db_session.scalars(
            select(Turn.status).where(Turn.conversation_id == conversation_id)
        )
    ).all()
    message_statuses = (
        await db_session.scalars(
            select(Message.status).where(Message.conversation_id == conversation_id)
        )
    ).all()
    assert turn_statuses == [RecordStatus.DELETED]
    assert message_statuses == [RecordStatus.DELETED, RecordStatus.DELETED]


async def test_create_running_for_user_and_get_normal_with_active_turn(
    database_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)

    async with db_session.begin():
        await ensure_test_user(db_session, user_id=1, display_name="User 1")
        await ensure_test_user(db_session, user_id=2, display_name="User 2")
        created = await conversations.create_running_for_user(
            1,
            CreateConversation(title="Atomic Running Conversation"),
        )
        assert created.agent_status is AgentStatus.RUNNING
        assert created.agent_started_at is not None
        assert created.agent_finished_at is None
        assert created.last_error_code is None
        assert created.last_error_message is None
        assert created.status is RecordStatus.NORMAL

        user_msg = await messages.create_user(
            1,
            created.id,
            CreateUserMessage(sequence_no=1, content="start", client_message_id=uuid4()),
        )
        running_turn = await turns.create_running(
            1,
            created.id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=user_msg.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )

    executed_statements: list[str] = []

    def _on_before_cursor_execute(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        del conn, cursor, parameters, context, executemany
        if statement.strip().upper() != "SELECT 1":
            executed_statements.append(statement)

    event.listen(database_engine.sync_engine, "before_cursor_execute", _on_before_cursor_execute)
    try:
        loaded = await conversations.get_normal_with_active_turn(1, created.id)
        assert isinstance(loaded, ConversationWithActiveTurn)
        assert loaded.conversation.id == created.id
        assert loaded.conversation.agent_status is AgentStatus.RUNNING
        assert loaded.active_turn_id == running_turn.id
        assert len(executed_statements) == 1
        assert "LATERAL" in executed_statements[0].upper()

        assert await conversations.get_normal_with_active_turn(2, created.id) is None
        assert await turns.get_running_turn_id(1, created.id) == running_turn.id
        assert await turns.get_running_turn_id(2, created.id) is None
    finally:
        event.remove(
            database_engine.sync_engine,
            "before_cursor_execute",
            _on_before_cursor_execute,
        )

    await db_session.rollback()
    async with db_session.begin():
        final_msg = await messages.create_assistant(
            1,
            created.id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=user_msg.id,
                turn_id=running_turn.id,
                content="done",
            ),
        )
        await turns.mark_completed(
            1,
            created.id,
            running_turn.id,
            final_message_id=final_msg.id,
            first_token_at=None,
        )
        # An inactive running turn must NOT be reported as active_turn_id.
        inactive_running = await turns.create_running(
            1,
            created.id,
            CreateTurn(
                turn_no=2,
                parent_turn_id=running_turn.id,
                request_message_id=user_msg.id,
                attempt_no=2,
                is_active=False,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        inactive_final_msg = await messages.create_assistant(
            1,
            created.id,
            CreateAssistantMessage(
                sequence_no=3,
                request_message_id=user_msg.id,
                turn_id=inactive_running.id,
                content="inactive done",
            ),
        )
        await turns.mark_completed(
            1,
            created.id,
            inactive_running.id,
            final_message_id=inactive_final_msg.id,
            first_token_at=None,
        )
        await conversations.mark_idle(1, created.id)

    idle_loaded = await conversations.get_normal_with_active_turn(1, created.id)
    assert idle_loaded is not None
    assert idle_loaded.conversation.agent_status is AgentStatus.IDLE
    assert idle_loaded.active_turn_id is None
    assert await turns.get_running_turn_id(1, created.id) is None

    await db_session.rollback()
    async with db_session.begin():
        assert await conversations.soft_delete_with_messages(1, created.id) is not None
    assert await conversations.get_normal_with_active_turn(1, created.id) is None


async def test_user_scoped_client_message_id_lookup_and_cross_conversation_uniqueness(
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    shared_client_id = uuid4()

    async with db_session.begin():
        conv1_id = await _create_user_and_conversation(db_session, user_id=1, title="Conv 1")
        conv2 = await conversations.create_for_user(1, CreateConversation(title="Conv 2"))
        other_user_conv_id = await _create_user_and_conversation(
            db_session,
            user_id=2,
            title="User 2 Conv",
        )
        user1_msg = await messages.create_user(
            1,
            conv1_id,
            CreateUserMessage(
                sequence_no=1,
                content="hello user 1",
                client_message_id=shared_client_id,
            ),
        )
        # Different user may reuse the exact same client_message_id.
        user2_msg = await messages.create_user(
            2,
            other_user_conv_id,
            CreateUserMessage(
                sequence_no=1,
                content="hello user 2",
                client_message_id=shared_client_id,
            ),
        )

    found_user1 = await messages.find_by_user_client_message_id(1, shared_client_id)
    found_user2 = await messages.find_by_user_client_message_id(2, shared_client_id)
    assert found_user1 == user1_msg
    assert found_user2 == user2_msg
    assert await messages.find_by_user_client_message_id(1, uuid4()) is None
    await db_session.rollback()

    # Same user inserting same client_message_id into a DIFFERENT conversation raises IntegrityError
    # on uq_messages_user_client_message.
    with pytest.raises(IntegrityError) as exc_info:
        async with db_session.begin():
            await messages.create_user(
                1,
                conv2.id,
                CreateUserMessage(
                    sequence_no=1,
                    content="cross-conversation duplicate",
                    client_message_id=shared_client_id,
                ),
            )
    assert "uq_messages_user_client_message" in str(exc_info.value)

    # Soft-deleting conv1 still allows find_by_user_client_message_id to locate the deleted row
    # so MessageSubmissionService can distinguish replay vs 409 client_message_id_conflict.
    async with db_session.begin():
        assert await conversations.soft_delete_with_messages(1, conv1_id) is not None

    deleted_found = await messages.find_by_user_client_message_id(1, shared_client_id)
    assert deleted_found is not None
    assert deleted_found.id == user1_msg.id
    assert deleted_found.conversation_id == conv1_id
    assert deleted_found.status is RecordStatus.DELETED


async def test_list_active_page_desc_and_batch_message_queries_enforce_isolation(
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)
    tool_call = PersistedToolCall(
        id="call_batch",
        function=ToolCallFunction(name="lookup", arguments='{"k":"v"}'),
    )

    async with db_session.begin():
        conv1_id = await _create_user_and_conversation(db_session, user_id=1, title="Conv 1")
        conv2 = await conversations.create_for_user(1, CreateConversation(title="Conv 2"))
        other_user_conv_id = await _create_user_and_conversation(
            db_session,
            user_id=2,
            title="Other User Conv",
        )

        # Turn 1 (active, normal) with assistant tool call, tool result, and final assistant.
        u1 = await messages.create_user(
            1,
            conv1_id,
            CreateUserMessage(sequence_no=1, content="q1", client_message_id=uuid4()),
        )
        t1 = await turns.create_running(
            1,
            conv1_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=u1.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        t1_a1 = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=u1.id,
                turn_id=t1.id,
                tool_calls=(tool_call,),
            ),
        )
        t1_tool = await messages.create_tool(
            1,
            conv1_id,
            CreateToolMessage(
                sequence_no=3,
                request_message_id=u1.id,
                turn_id=t1.id,
                tool_call_id="call_batch",
                content='{"ok":true}',
            ),
        )
        t1_final = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=4,
                request_message_id=u1.id,
                turn_id=t1.id,
                content="a1",
            ),
        )
        await turns.mark_completed(
            1,
            conv1_id,
            t1.id,
            final_message_id=t1_final.id,
            first_token_at=None,
        )

        # Turn 2 (inactive, is_active=False) - must be skipped by list_active_page_desc.
        t2_inactive = await turns.create_running(
            1,
            conv1_id,
            CreateTurn(
                turn_no=2,
                parent_turn_id=t1.id,
                request_message_id=u1.id,
                attempt_no=2,
                is_active=False,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        t2_msg = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=5,
                request_message_id=u1.id,
                turn_id=t2_inactive.id,
                content="inactive reply",
            ),
        )
        await turns.mark_completed(
            1,
            conv1_id,
            t2_inactive.id,
            final_message_id=t2_msg.id,
            first_token_at=None,
        )

        # Turn 3 (soft-deleted turn) - must be skipped by list_active_page_desc and step queries.
        u3 = await messages.create_user(
            1,
            conv1_id,
            CreateUserMessage(sequence_no=6, content="q3", client_message_id=uuid4()),
        )
        t3_deleted = await turns.create_running(
            1,
            conv1_id,
            CreateTurn(
                turn_no=3,
                parent_turn_id=t1.id,
                request_message_id=u3.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        t3_msg = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=7,
                request_message_id=u3.id,
                turn_id=t3_deleted.id,
                content="deleted turn reply",
            ),
        )
        await turns.mark_completed(
            1,
            conv1_id,
            t3_deleted.id,
            final_message_id=t3_msg.id,
            first_token_at=None,
        )
        await db_session.execute(
            update(Turn).where(Turn.id == t3_deleted.id).values(status=RecordStatus.DELETED)
        )

        # Turn 4 (active, normal)
        u4 = await messages.create_user(
            1,
            conv1_id,
            CreateUserMessage(sequence_no=8, content="q4", client_message_id=uuid4()),
        )
        t4 = await turns.create_running(
            1,
            conv1_id,
            CreateTurn(
                turn_no=4,
                parent_turn_id=t1.id,
                request_message_id=u4.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        t4_final = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=9,
                request_message_id=u4.id,
                turn_id=t4.id,
                content="a4",
            ),
        )
        await turns.mark_completed(
            1,
            conv1_id,
            t4.id,
            final_message_id=t4_final.id,
            first_token_at=None,
        )

        # Turn 5 (active, normal, running) + a soft-deleted step message inside t5
        u5 = await messages.create_user(
            1,
            conv1_id,
            CreateUserMessage(sequence_no=10, content="q5", client_message_id=uuid4()),
        )
        t5 = await turns.create_running(
            1,
            conv1_id,
            CreateTurn(
                turn_no=5,
                parent_turn_id=t4.id,
                request_message_id=u5.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        t5_deleted_msg = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=11,
                request_message_id=u5.id,
                turn_id=t5.id,
                content="soft-deleted step",
            ),
        )
        await db_session.execute(
            update(Message)
            .where(Message.id == t5_deleted_msg.id)
            .values(status=RecordStatus.DELETED)
        )

        # Cross-conversation and cross-user turns/messages to verify zero leakage.
        c2_u1 = await messages.create_user(
            1,
            conv2.id,
            CreateUserMessage(sequence_no=1, content="c2 q1", client_message_id=uuid4()),
        )
        c2_t1 = await turns.create_running(
            1,
            conv2.id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=c2_u1.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        c2_a1 = await messages.create_assistant(
            1,
            conv2.id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=c2_u1.id,
                turn_id=c2_t1.id,
                content="c2 secret",
            ),
        )

        u2_req = await messages.create_user(
            2,
            other_user_conv_id,
            CreateUserMessage(sequence_no=1, content="user2 q", client_message_id=uuid4()),
        )
        u2_turn = await turns.create_running(
            2,
            other_user_conv_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=u2_req.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )
        u2_ans = await messages.create_assistant(
            2,
            other_user_conv_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=u2_req.id,
                turn_id=u2_turn.id,
                content="user2 secret",
            ),
        )

    # list_active_page_desc: returns [5, 4] then [1], skipping turn 2 (inactive) & 3 (deleted).
    page1 = await turns.list_active_page_desc(1, conv1_id, before_turn_no=None, limit=2)
    assert [turn.turn_no for turn in page1] == [5, 4]

    page2 = await turns.list_active_page_desc(
        1,
        conv1_id,
        before_turn_no=page1[-1].turn_no,
        limit=2,
    )
    assert [turn.turn_no for turn in page2] == [1]

    page3 = await turns.list_active_page_desc(
        1,
        conv1_id,
        before_turn_no=page2[-1].turn_no,
        limit=2,
    )
    assert page3 == ()
    assert await turns.list_active_page_desc(1, conv1_id, before_turn_no=None, limit=0) == ()
    assert await turns.list_active_page_desc(2, conv1_id, before_turn_no=None, limit=10) == ()

    # list_by_ids: enforces tenant + conversation + normal status + sequence_no ASC.
    assert await messages.list_by_ids(1, conv1_id, ()) == ()
    by_ids = await messages.list_by_ids(
        1,
        conv1_id,
        (t4_final.id, u1.id, t4_final.id, t5_deleted_msg.id, c2_a1.id, u2_ans.id),
    )
    assert [msg.id for msg in by_ids] == [u1.id, t4_final.id]
    assert await messages.list_by_ids(2, conv1_id, (u1.id, t4_final.id)) == ()

    # list_step_messages_for_turns: returns strictly normal messages for requested normal turns
    # in (user_id, conversation_id) ordered by sequence_no ASC, ignoring cross-conv/deleted turns.
    assert await messages.list_step_messages_for_turns(1, conv1_id, ()) == ()
    steps = await messages.list_step_messages_for_turns(
        1,
        conv1_id,
        (t4.id, t1.id, t3_deleted.id, t5.id, c2_t1.id, u2_turn.id),
    )
    assert [msg.id for msg in steps] == [t1_a1.id, t1_tool.id, t1_final.id, t4_final.id]
    assert [msg.sequence_no for msg in steps] == [2, 3, 4, 9]
    assert await messages.list_step_messages_for_turns(2, conv1_id, (t1.id, t4.id)) == ()


async def test_get_turn_stream_state_and_mark_completed_explicit_finished_at(
    database_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    turns = TurnRepository(db_session)
    explicit_finished_at = datetime(2026, 12, 5, 12, 34, 56, 123456, tzinfo=UTC)

    async with db_session.begin():
        conv1_id = await _create_user_and_conversation(db_session, user_id=1, title="Conv 1")
        conv2 = await conversations.create_for_user(1, CreateConversation(title="Conv 2"))
        await ensure_test_user(db_session, user_id=2, display_name="User 2")

        u1 = await messages.create_user(
            1,
            conv1_id,
            CreateUserMessage(sequence_no=1, content="hello", client_message_id=uuid4()),
        )
        t1 = await turns.create_running(
            1,
            conv1_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=u1.id,
                provider="openai",
                model="gpt-4o-mini",
            ),
        )

    executed_statements: list[str] = []

    def _on_before_cursor_execute(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        del conn, cursor, parameters, context, executemany
        if statement.strip().upper() != "SELECT 1":
            executed_statements.append(statement)

    event.listen(database_engine.sync_engine, "before_cursor_execute", _on_before_cursor_execute)
    try:
        state = await turns.get_turn_stream_state(1, conv1_id, t1.id)
        assert state == TurnStreamState(
            user_id=1,
            conversation_id=conv1_id,
            turn_id=t1.id,
            turn_status=TurnStatus.RUNNING,
        )
        assert len(executed_statements) == 1
        assert "JOIN" in executed_statements[0].upper()

        # Wrong user or wrong conversation returns None.
        assert await turns.get_turn_stream_state(2, conv1_id, t1.id) is None
        assert await turns.get_turn_stream_state(1, conv2.id, t1.id) is None
    finally:
        event.remove(
            database_engine.sync_engine,
            "before_cursor_execute",
            _on_before_cursor_execute,
        )

    # mark_completed with explicit finished_at stores the exact UTC timestamp.
    await db_session.rollback()
    async with db_session.begin():
        final_msg = await messages.create_assistant(
            1,
            conv1_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=u1.id,
                turn_id=t1.id,
                content="completed",
            ),
        )
        completed = await turns.mark_completed(
            1,
            conv1_id,
            t1.id,
            final_message_id=final_msg.id,
            first_token_at=None,
            finished_at=explicit_finished_at,
        )
    assert completed is not None
    assert completed.turn_status is TurnStatus.COMPLETED
    assert completed.finished_at == explicit_finished_at

    completed_state = await turns.get_turn_stream_state(1, conv1_id, t1.id)
    assert completed_state == TurnStreamState(
        user_id=1,
        conversation_id=conv1_id,
        turn_id=t1.id,
        turn_status=TurnStatus.COMPLETED,
    )

    # Soft-deleting ONLY the turn causes get_turn_stream_state to return None.
    await db_session.rollback()
    async with db_session.begin():
        await db_session.execute(
            update(Turn).where(Turn.id == t1.id).values(status=RecordStatus.DELETED)
        )
    assert await turns.get_turn_stream_state(1, conv1_id, t1.id) is None

    # Restore turn to normal, then soft-delete ONLY the conversation -> returns None.
    await db_session.rollback()
    async with db_session.begin():
        await db_session.execute(
            update(Turn).where(Turn.id == t1.id).values(status=RecordStatus.NORMAL)
        )
        await db_session.execute(
            update(Conversation)
            .where(Conversation.id == conv1_id)
            .values(status=RecordStatus.DELETED)
        )
    assert await turns.get_turn_stream_state(1, conv1_id, t1.id) is None
