"""Message submission transaction, idempotency, quota, and repair integration."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from backend.app.agent import (
    AgentLoopLaunchRequest,
    AgentStatus,
    BaseAgentLoopLauncher,
    TurnStatus,
)
from backend.app.common.errors import AppError
from backend.app.db import (
    AsyncSessionFactory,
    Conversation,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateUserMessage,
    MessageRepository,
    TurnRepository,
    session_scope,
)
from backend.app.services.message_submission import (
    MessageSubmissionResult,
    MessageSubmissionService,
)
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import update

pytestmark = pytest.mark.asyncio


class FailingLauncher(BaseAgentLoopLauncher):
    """Test-only launcher exercising the repair transaction."""

    def start(self, request: AgentLoopLaunchRequest) -> None:
        del request
        raise RuntimeError("test launcher refused request")


class CommitObservingLauncher(BaseAgentLoopLauncher):
    """Observe committed state from a separately owned Session started by start()."""

    def __init__(self, session_factory: AsyncSessionFactory) -> None:
        self._session_factory = session_factory
        self._task: asyncio.Task[None] | None = None
        self._observed = asyncio.Event()
        self.observation: tuple[bool, bool, bool] | None = None

    def start(self, request: AgentLoopLaunchRequest) -> None:
        self._task = asyncio.create_task(self._observe(request))

    async def wait(self) -> tuple[bool, bool, bool]:
        await self._observed.wait()
        if self._task is None:
            raise AssertionError("launcher did not create its observation task")
        await self._task
        if self.observation is None:
            raise AssertionError("launcher did not record an observation")
        return self.observation

    async def _observe(self, request: AgentLoopLaunchRequest) -> None:
        try:
            context = request.context
            async with self._session_factory() as session:
                message = await MessageRepository(session).get_normal_for_user(
                    context.user_id,
                    context.conversation_id,
                    context.request_message_id,
                )
                conversation = await ConversationRepository(
                    session
                ).get_normal_for_user(
                    context.user_id,
                    context.conversation_id,
                )
                turn = await TurnRepository(session).get_normal_for_user(
                    context.user_id,
                    context.conversation_id,
                    context.turn_id,
                )
            self.observation = (
                message is not None,
                conversation is not None
                and conversation.agent_status is AgentStatus.RUNNING,
                turn is not None and turn.turn_status is TurnStatus.RUNNING,
            )
        finally:
            self._observed.set()


async def _create_conversation(client: AsyncClient) -> int:
    response = await client.post("/api/v1/conversations", json={})
    assert response.status_code == 201
    return int(response.json()["id"])


async def test_submit_message_commits_then_launches_and_replays_idempotently(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
    http_session_factory: AsyncSessionFactory,
) -> None:
    conversation_id = await _create_conversation(http_client)
    client_message_id = str(uuid4())
    body = {
        "content": "  First user message  ",
        "client_message_id": client_message_id,
    }

    accepted = await http_client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json=body,
    )
    replay = await http_client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json=body,
    )

    assert accepted.status_code == replay.status_code == 202
    assert accepted.json()["user_message"]["id"] == replay.json()["user_message"]["id"]
    assert accepted.json()["user_message"]["turn_id"] is None
    assert accepted.json()["turn"]["id"] == replay.json()["turn"]["id"]
    assert accepted.json()["conversation"]["agent_status"] == "running"
    assert accepted.json()["conversation"]["title"] == "First user message"
    assert len(launch_requests) == 1
    context = launch_requests[0].context
    assert context.user_id == 1
    assert context.conversation_id == conversation_id
    assert str(context.request_message_id) == accepted.json()["user_message"]["id"]
    assert str(context.turn_id) == accepted.json()["turn"]["id"]

    async with http_session_factory() as session:
        stored = await MessageRepository(session).find_user_by_client_message_id(
            1,
            conversation_id,
            UUID(client_message_id),
        )
    assert stored is not None
    assert stored.id == context.request_message_id


async def test_launcher_observes_committed_message_and_running_state(
    http_session_factory: AsyncSessionFactory,
    registered_user: None,
) -> None:
    del registered_user
    async with session_scope(http_session_factory) as session:
        conversation = await ConversationRepository(session).create_for_user(
            1,
            CreateConversation(title="commit ordering"),
        )
    launcher = CommitObservingLauncher(http_session_factory)
    service = MessageSubmissionService(
        http_session_factory,
        launcher,
        max_active_loops_per_user=4,
        max_message_length=32768,
        provider_name="openai_chat_completions",
        model_name="test-model",
    )

    await service.submit(
        user_id=1,
        conversation_id=conversation.id,
        content="observe committed state",
        client_message_id=uuid4(),
    )

    assert await launcher.wait() == (True, True, True)


async def test_message_history_paginates_by_sequence(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    conversation_id = await _create_conversation(http_client)
    async with session_scope(http_session_factory) as session:
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        await conversations.lock_normal_for_user(1, conversation_id)
        for sequence_no in range(1, 4):
            await messages.create_user(
                1,
                conversation_id,
                CreateUserMessage(
                    sequence_no=sequence_no,
                    content=f"message-{sequence_no}",
                    client_message_id=uuid4(),
                ),
            )

    first = await http_client.get(
        f"/api/v1/conversations/{conversation_id}/messages?limit=2"
    )
    second = await http_client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        params={"cursor": first.json()["next_cursor"], "limit": 2},
    )

    assert [item["sequence_no"] for item in first.json()["items"]] == ["1", "2"]
    assert [item["sequence_no"] for item in second.json()["items"]] == ["3"]
    assert second.json()["next_cursor"] is None


async def test_busy_quota_and_validation_errors_are_stable(
    http_client: AsyncClient,
) -> None:
    conversation_ids = [await _create_conversation(http_client) for _ in range(5)]
    for conversation_id in conversation_ids[:4]:
        response = await http_client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "run", "client_message_id": str(uuid4())},
        )
        assert response.status_code == 202

    busy = await http_client.post(
        f"/api/v1/conversations/{conversation_ids[0]}/messages",
        json={"content": "again", "client_message_id": str(uuid4())},
    )
    quota = await http_client.post(
        f"/api/v1/conversations/{conversation_ids[4]}/messages",
        json={"content": "quota", "client_message_id": str(uuid4())},
    )
    blank = await http_client.post(
        f"/api/v1/conversations/{conversation_ids[4]}/messages",
        json={"content": " ", "client_message_id": str(uuid4())},
    )
    invalid_uuid = await http_client.post(
        f"/api/v1/conversations/{conversation_ids[4]}/messages",
        json={"content": "valid", "client_message_id": "not-a-uuid"},
    )
    too_long = await http_client.post(
        f"/api/v1/conversations/{conversation_ids[4]}/messages",
        json={"content": "x" * 32769, "client_message_id": str(uuid4())},
    )

    assert busy.status_code == 409
    assert busy.json()["error"]["code"] == "conversation_agent_busy"
    assert quota.status_code == 429
    assert quota.json()["error"]["code"] == "agent_loop_quota_exceeded"
    assert blank.status_code == invalid_uuid.status_code == too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "message_too_long"


async def test_concurrent_submission_starts_at_most_one_loop(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
) -> None:
    conversation_id = await _create_conversation(http_client)

    first, second = await asyncio.gather(
        http_client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "first", "client_message_id": str(uuid4())},
        ),
        http_client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "second", "client_message_id": str(uuid4())},
        ),
    )

    assert sorted((first.status_code, second.status_code)) == [202, 409]
    assert len(launch_requests) == 1


async def test_concurrent_idempotent_submission_returns_one_message(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
) -> None:
    conversation_id = await _create_conversation(http_client)
    client_message_id = str(uuid4())
    body = {"content": "same", "client_message_id": client_message_id}

    first, second = await asyncio.gather(
        http_client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json=body,
        ),
        http_client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json=body,
        ),
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["user_message"]["id"] == second.json()["user_message"]["id"]
    assert len(launch_requests) == 1


async def test_concurrent_cross_conversation_submissions_respect_user_quota(
    http_session_factory: AsyncSessionFactory,
    recording_launcher: BaseAgentLoopLauncher,
    launch_requests: list[AgentLoopLaunchRequest],
    registered_user: None,
) -> None:
    del registered_user
    async with session_scope(http_session_factory) as session:
        conversations = ConversationRepository(session)
        first = await conversations.create_for_user(
            1,
            CreateConversation(title="first"),
        )
        second = await conversations.create_for_user(
            1,
            CreateConversation(title="second"),
        )
    service = MessageSubmissionService(
        http_session_factory,
        recording_launcher,
        max_active_loops_per_user=1,
        max_message_length=32768,
        provider_name="openai_chat_completions",
        model_name="test-model",
    )
    barrier = asyncio.Barrier(2)

    async def submit(
        conversation_id: int,
    ) -> MessageSubmissionResult | AppError:
        await barrier.wait()
        try:
            return await service.submit(
                user_id=1,
                conversation_id=conversation_id,
                content=f"submit {conversation_id}",
                client_message_id=uuid4(),
            )
        except AppError as exc:
            return exc

    outcomes = await asyncio.gather(submit(first.id), submit(second.id))
    accepted = [
        outcome for outcome in outcomes if isinstance(outcome, MessageSubmissionResult)
    ]
    rejected = [outcome for outcome in outcomes if isinstance(outcome, AppError)]

    assert len(accepted) == 1
    assert len(rejected) == 1
    assert rejected[0].code == "agent_loop_quota_exceeded"
    assert len(launch_requests) == 1


async def test_launcher_failure_preserves_message_and_marks_failed(
    http_client: AsyncClient,
    http_app: FastAPI,
    http_session_factory: AsyncSessionFactory,
) -> None:
    conversation_id = await _create_conversation(http_client)
    http_app.state.agent_loop_launcher = FailingLauncher()

    response = await http_client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "persist me", "client_message_id": str(uuid4())},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "agent_launcher_unavailable"
    async with http_session_factory() as session:
        conversation = await ConversationRepository(session).get_normal_for_user(
            1,
            conversation_id,
        )
        messages = await MessageRepository(session).list_normal_for_conversation(
            1,
            conversation_id,
            sequence_cursor=None,
            limit=10,
        )
        turns = await TurnRepository(session).list_active_for_conversation(
            1,
            conversation_id,
        )
    assert conversation is not None
    assert conversation.agent_status is AgentStatus.FAILED
    assert conversation.last_error_code == "agent_launcher_unavailable"
    assert len(messages) == 1
    assert messages[0].content == "persist me"
    assert len(turns) == 1
    assert turns[0].turn_status is TurnStatus.FAILED
    assert turns[0].error_code == "agent_launcher_unavailable"
    assert turns[0].error_message == "The agent loop could not be started."
    assert turns[0].finished_at is not None


async def test_old_launch_failure_claim_cannot_fail_a_newer_loop(
    http_session_factory: AsyncSessionFactory,
    recording_launcher: BaseAgentLoopLauncher,
    registered_user: None,
) -> None:
    del registered_user
    async with session_scope(http_session_factory) as session:
        conversation = await ConversationRepository(session).create_for_user(
            1,
            CreateConversation(title="claim race"),
        )
    service = MessageSubmissionService(
        http_session_factory,
        recording_launcher,
        max_active_loops_per_user=4,
        max_message_length=32768,
        provider_name="openai_chat_completions",
        model_name="test-model",
    )
    result = await service.submit(
        user_id=1,
        conversation_id=conversation.id,
        content="old claim",
        client_message_id=uuid4(),
    )
    old_started_at = result.conversation.agent_started_at
    assert old_started_at is not None

    async with session_scope(http_session_factory) as session:
        conversations = ConversationRepository(session)
        await conversations.mark_failed(
            1,
            conversation.id,
            error_code="old_finished",
            error_message="old loop finished",
        )
        await session.execute(
            update(Conversation)
            .where(Conversation.id == conversation.id)
            .values(
                agent_status=AgentStatus.RUNNING,
                agent_started_at=old_started_at + timedelta(seconds=1),
            )
        )
        newer = await conversations.get_normal_for_user(1, conversation.id)
    assert newer is not None
    assert newer.agent_started_at != old_started_at

    await service._repair_launch_failure(
        user_id=1,
        conversation_id=conversation.id,
        request_message_id=result.user_message.id,
        turn_id=result.turn.id,
        claimed_started_at=old_started_at,
    )

    async with http_session_factory() as session:
        current = await ConversationRepository(session).get_normal_for_user(
            1,
            conversation.id,
        )
        stored_turn = await TurnRepository(session).get_normal_for_user(
            1,
            conversation.id,
            result.turn.id,
        )
    assert current is not None
    assert current.agent_status is AgentStatus.RUNNING
    assert current.agent_started_at == newer.agent_started_at
    assert stored_turn is not None
    assert stored_turn.turn_status is TurnStatus.RUNNING


async def test_submit_message_creates_chained_turns_and_idempotent_replay_returns_same_turn(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
    http_session_factory: AsyncSessionFactory,
) -> None:
    conversation_id = await _create_conversation(http_client)
    client_id_1 = str(uuid4())
    client_id_2 = str(uuid4())

    first = await http_client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "first", "client_message_id": client_id_1},
    )
    assert first.status_code == 202
    first_body = first.json()
    t1 = first_body["turn"]
    assert t1["turn_no"] == "1"
    assert t1["parent_turn_id"] is None
    assert t1["request_message_id"] == first_body["user_message"]["id"]
    assert t1["attempt_no"] == 1
    assert t1["is_active"] is True
    assert t1["turn_status"] == "running"
    assert t1["final_message_id"] is None
    assert t1["provider"] == "openai_chat_completions"
    assert t1["model"] == "test-model"
    assert t1["model_calls"] == 0
    assert t1["tool_calls"] == 0
    assert t1["usage"] is None
    assert t1["error"] is None
    assert first_body["user_message"]["turn_id"] is None

    replay = await http_client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "first", "client_message_id": client_id_1},
    )
    assert replay.status_code == 202
    assert replay.json()["turn"]["id"] == t1["id"]
    assert len(launch_requests) == 1

    async with session_scope(http_session_factory) as session:
        assistant = await MessageRepository(session).create_assistant(
            1,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=int(first_body["user_message"]["id"]),
                turn_id=int(t1["id"]),
                content="first reply",
            ),
        )
        await TurnRepository(session).mark_completed(
            1,
            conversation_id,
            int(t1["id"]),
            final_message_id=assistant.id,
            first_token_at=None,
        )
        await ConversationRepository(session).mark_idle(1, conversation_id)

    second = await http_client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "second", "client_message_id": client_id_2},
    )
    assert second.status_code == 202
    t2 = second.json()["turn"]
    assert t2["turn_no"] == "2"
    assert t2["parent_turn_id"] == t1["id"]
    assert t2["request_message_id"] == second.json()["user_message"]["id"]
    assert t2["attempt_no"] == 1
    assert t2["is_active"] is True
    assert len(launch_requests) == 2
    assert str(launch_requests[1].context.turn_id) == t2["id"]

    history = await http_client.get(f"/api/v1/conversations/{conversation_id}/messages")
    assert history.status_code == 200
    items = history.json()["items"]
    assert [item["turn_id"] for item in items] == [None, t1["id"], None]
