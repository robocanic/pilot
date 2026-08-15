"""Real row-lock concurrency tests using explicit barriers."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from backend.app.db import (
    AsyncSessionFactory,
    ConversationRepository,
    CreateConversation,
    CreateUserMessage,
    MessageRepository,
    UserRepository,
)
from backend.tests.support.users import ensure_test_user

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
