"""Real row-lock concurrency tests using explicit barriers."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateConversation,
    CreateTurn,
    CreateUserMessage,
    MessageRepository,
    TurnRepository,
    UserRepository,
)
from backend.tests.support.users import ensure_test_user
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.asyncio


async def _seed_two_conversations(factory: AsyncSessionFactory) -> tuple[int, int]:
    async with factory() as session, session.begin():
        await ensure_test_user(session, user_id=1, display_name="User")
        conversations = ConversationRepository(session)
        first = await conversations.create_for_user(1, CreateConversation(title="First"))
        second = await conversations.create_for_user(1, CreateConversation(title="Second"))
        return first.id, second.id


async def test_same_conversation_cannot_be_claimed_twice(
    session_factory: AsyncSessionFactory,
) -> None:
    conversation_id, _ = await _seed_two_conversations(session_factory)
    first_claimed = asyncio.Event()
    release_first = asyncio.Event()
    second_attempted = asyncio.Event()

    async def first_transaction() -> bool:
        async with session_factory() as session, session.begin():
            await UserRepository(session).lock_normal_by_id(1)
            repository = ConversationRepository(session)
            await repository.lock_normal_for_user(1, conversation_id)
            claimed = await repository.mark_running(1, conversation_id)
            first_claimed.set()
            await release_first.wait()
            return claimed is not None

    async def second_transaction() -> bool:
        await first_claimed.wait()
        async with session_factory() as session, session.begin():
            second_attempted.set()
            await UserRepository(session).lock_normal_by_id(1)
            repository = ConversationRepository(session)
            await repository.lock_normal_for_user(1, conversation_id)
            claimed = await repository.mark_running(1, conversation_id)
            return claimed is not None

    async with asyncio.TaskGroup() as group:
        first_task = group.create_task(first_transaction())
        second_task = group.create_task(second_transaction())
        await second_attempted.wait()
        done, _ = await asyncio.wait({second_task}, timeout=0)
        assert second_task not in done
        release_first.set()
    assert first_task.result() is True
    assert second_task.result() is False


async def test_user_lock_serializes_cross_conversation_quota_checks(
    session_factory: AsyncSessionFactory,
) -> None:
    first_id, second_id = await _seed_two_conversations(session_factory)
    first_user_locked = asyncio.Event()
    second_user_attempted = asyncio.Event()
    release_first = asyncio.Event()

    async def hold_first_scope() -> None:
        async with session_factory() as session, session.begin():
            await UserRepository(session).lock_normal_by_id(1)
            first_user_locked.set()
            await ConversationRepository(session).lock_normal_for_user(1, first_id)
            await release_first.wait()

    async def enter_second_scope() -> bool:
        await first_user_locked.wait()
        async with session_factory() as session, session.begin():
            second_user_attempted.set()
            user = await UserRepository(session).lock_normal_by_id(1)
            conversation = await ConversationRepository(session).lock_normal_for_user(
                1,
                second_id,
            )
            return user is not None and conversation is not None

    async with asyncio.TaskGroup() as group:
        first_task = group.create_task(hold_first_scope())
        second_task = group.create_task(enter_second_scope())
        await second_user_attempted.wait()
        done, _ = await asyncio.wait({second_task}, timeout=0)
        assert second_task not in done
        release_first.set()
    assert first_task.result() is None
    assert second_task.result() is True


async def test_sequence_allocation_is_serialized_by_conversation_lock(
    session_factory: AsyncSessionFactory,
) -> None:
    conversation_id, _ = await _seed_two_conversations(session_factory)
    first_created = asyncio.Event()
    second_attempted = asyncio.Event()
    release_first = asyncio.Event()

    async def create_message(content: str, gate: bool) -> int:
        async with session_factory() as session, session.begin():
            if not gate:
                second_attempted.set()
            await UserRepository(session).lock_normal_by_id(1)
            await ConversationRepository(session).lock_normal_for_user(1, conversation_id)
            messages = MessageRepository(session)
            sequence_no = await messages.next_sequence_no_while_conversation_locked(
                1,
                conversation_id,
            )
            await messages.create_user(
                1,
                conversation_id,
                CreateUserMessage(
                    sequence_no=sequence_no,
                    content=content,
                    client_message_id=uuid4(),
                ),
            )
            if gate:
                first_created.set()
                await release_first.wait()
            return sequence_no

    async with asyncio.TaskGroup() as group:
        first_task = group.create_task(create_message("first", True))
        await first_created.wait()
        second_task = group.create_task(create_message("second", False))
        await second_attempted.wait()
        done, _ = await asyncio.wait({second_task}, timeout=0)
        assert second_task not in done
        release_first.set()
    assert first_task.result() == 1
    assert second_task.result() == 2


async def test_turn_no_allocation_is_serialized_by_conversation_lock(
    session_factory: AsyncSessionFactory,
) -> None:
    conversation_id, _ = await _seed_two_conversations(session_factory)
    first_created = asyncio.Event()
    second_attempted = asyncio.Event()
    release_first = asyncio.Event()

    async def create_turn(content: str, gate: bool) -> int:
        async with session_factory() as session, session.begin():
            if not gate:
                second_attempted.set()
            await UserRepository(session).lock_normal_by_id(1)
            await ConversationRepository(session).lock_normal_for_user(1, conversation_id)
            messages = MessageRepository(session)
            turns = TurnRepository(session)
            user_message = await messages.create_user(
                1,
                conversation_id,
                CreateUserMessage(
                    sequence_no=await messages.next_sequence_no_while_conversation_locked(
                        1,
                        conversation_id,
                    ),
                    content=content,
                    client_message_id=uuid4(),
                ),
            )
            turn_no = await turns.next_turn_no_while_conversation_locked(1, conversation_id)
            created = await turns.create_running(
                1,
                conversation_id,
                CreateTurn(
                    turn_no=turn_no,
                    parent_turn_id=None,
                    request_message_id=user_message.id,
                    provider="openai",
                    model="gpt-4o-mini",
                ),
            )
            if gate:
                await turns.mark_failed(
                    1,
                    conversation_id,
                    created.id,
                    error_code="agent_execution_failed",
                    error_message="failed",
                    first_token_at=None,
                )
                first_created.set()
                await release_first.wait()
            return turn_no

    async with asyncio.TaskGroup() as group:
        first_task = group.create_task(create_turn("first", True))
        await first_created.wait()
        second_task = group.create_task(create_turn("second", False))
        await second_attempted.wait()
        done, _ = await asyncio.wait({second_task}, timeout=0)
        assert second_task not in done
        release_first.set()
    assert first_task.result() == 1
    assert second_task.result() == 2


async def test_concurrent_running_turns_for_same_conversation_rejected_by_partial_unique_index(
    session_factory: AsyncSessionFactory,
) -> None:
    conversation_id, _ = await _seed_two_conversations(session_factory)
    async with session_factory() as session, session.begin():
        messages = MessageRepository(session)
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

    first_inserted = asyncio.Event()
    second_started = asyncio.Event()
    release_first = asyncio.Event()

    async def insert_first() -> int:
        async with session_factory() as session, session.begin():
            created = await TurnRepository(session).create_running(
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
            first_inserted.set()
            await release_first.wait()
            return created.id

    async def insert_second() -> None:
        await first_inserted.wait()
        async with session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    second_started.set()
                    await TurnRepository(session).create_running(
                        1,
                        conversation_id,
                        CreateTurn(
                            turn_no=2,
                            parent_turn_id=None,
                            request_message_id=user_2.id,
                            provider="openai",
                            model="gpt-4o-mini",
                        ),
                    )

    first_task = asyncio.create_task(insert_first())
    second_task = asyncio.create_task(insert_second())
    await second_started.wait()
    release_first.set()
    first_id, _ = await asyncio.gather(first_task, second_task)
    assert first_id > 0


async def test_concurrent_cross_conversation_client_message_id_has_one_winner(
    session_factory: AsyncSessionFactory,
) -> None:
    first_conv_id, second_conv_id = await _seed_two_conversations(session_factory)
    shared_client_id = uuid4()
    first_inserted = asyncio.Event()
    second_started = asyncio.Event()
    release_first = asyncio.Event()

    async def insert_in_first() -> int:
        async with session_factory() as session, session.begin():
            created = await MessageRepository(session).create_user(
                1,
                first_conv_id,
                CreateUserMessage(
                    sequence_no=1,
                    content="first",
                    client_message_id=shared_client_id,
                ),
            )
            first_inserted.set()
            await release_first.wait()
            return created.id

    async def insert_in_second() -> None:
        await first_inserted.wait()
        async with session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    second_started.set()
                    await MessageRepository(session).create_user(
                        1,
                        second_conv_id,
                        CreateUserMessage(
                            sequence_no=1,
                            content="second",
                            client_message_id=shared_client_id,
                        ),
                    )

    first_task = asyncio.create_task(insert_in_first())
    second_task = asyncio.create_task(insert_in_second())
    await second_started.wait()
    release_first.set()
    winner_id, _ = await asyncio.gather(first_task, second_task)

    async with session_factory() as session:
        winner = await MessageRepository(session).find_by_user_client_message_id(
            1,
            shared_client_id,
        )
    assert winner is not None
    assert winner.id == winner_id
    assert winner.conversation_id == first_conv_id
