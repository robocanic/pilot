"""Unified POST /api/v1/conversations submission, idempotency, conflict, quota, and repair integration."""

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
    MessageRepository,
    TurnRepository,
    session_scope,
)
from backend.app.services.message_submission import (
    MessageSubmissionService,
    TurnSubmissionResult,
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


async def _complete_turn_and_mark_idle(
    session_factory: AsyncSessionFactory,
    *,
    user_id: int = 1,
    conversation_id: int,
    turn_id: int,
    request_message_id: int,
    reply_text: str = "reply",
) -> int:
    async with session_scope(session_factory) as session:
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        conversations = ConversationRepository(session)
        seq = await messages.next_sequence_no_while_conversation_locked(
            user_id,
            conversation_id,
        )
        assistant = await messages.create_assistant(
            user_id,
            conversation_id,
            CreateAssistantMessage(
                sequence_no=seq,
                request_message_id=request_message_id,
                turn_id=turn_id,
                content=reply_text,
            ),
        )
        await turns.mark_completed(
            user_id,
            conversation_id,
            turn_id,
            final_message_id=assistant.id,
            first_token_at=None,
        )
        await conversations.mark_idle(user_id, conversation_id)
        return assistant.id


async def test_submit_new_conversation_commits_launches_and_replays_idempotently(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
    http_session_factory: AsyncSessionFactory,
) -> None:
    client_message_id = str(uuid4())
    body = {
        "content": "  First user message  ",
        "client_message_id": client_message_id,
    }

    accepted = await http_client.post("/api/v1/conversations", json=body)
    replay = await http_client.post("/api/v1/conversations", json=body)

    assert accepted.status_code == replay.status_code == 202
    a_body = accepted.json()
    r_body = replay.json()
    assert a_body["conversation"]["id"] == r_body["conversation"]["id"]
    assert a_body["conversation"]["agent_status"] == "running"
    assert a_body["conversation"]["title"] == "First user message"
    assert a_body["conversation"]["active_turn_id"] == a_body["turn"]["id"]
    assert a_body["turn"]["id"] == r_body["turn"]["id"]
    assert a_body["turn"]["turn_no"] == "1"
    assert a_body["turn"]["parent_turn_id"] is None
    assert a_body["turn"]["user_message"]["id"] == a_body["turn"]["request_message_id"]
    assert a_body["turn"]["user_message"]["content"] == "  First user message  "
    assert a_body["turn"]["final_message"] is None
    assert (
        a_body["turn"]["events_url"]
        == f"/api/v1/conversations/{a_body['conversation']['id']}/turns/{a_body['turn']['id']}/events"
    )
    assert len(launch_requests) == 1
    context = launch_requests[0].context
    assert context.user_id == 1
    assert str(context.conversation_id) == a_body["conversation"]["id"]
    assert str(context.request_message_id) == a_body["turn"]["request_message_id"]
    assert str(context.turn_id) == a_body["turn"]["id"]

    async with http_session_factory() as session:
        stored = await MessageRepository(session).find_by_user_client_message_id(
            1,
            UUID(client_message_id),
        )
    assert stored is not None
    assert stored.id == context.request_message_id
    assert stored.turn_id is None


async def test_submit_legacy_post_messages_route_is_removed(
    http_client: AsyncClient,
) -> None:
    created = await http_client.post(
        "/api/v1/conversations",
        json={"content": "hello", "client_message_id": str(uuid4())},
    )
    assert created.status_code == 202
    conv_id = created.json()["conversation"]["id"]

    legacy_post = await http_client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "legacy", "client_message_id": str(uuid4())},
    )
    legacy_events = await http_client.get(f"/api/v1/conversations/{conv_id}/events")

    assert legacy_post.status_code == 405
    assert legacy_post.json()["error"]["code"] == "method_not_allowed"
    assert legacy_events.status_code == 404
    assert legacy_events.json()["error"]["code"] == "route_not_found"


async def test_client_message_id_conflicts_across_conversations_and_deleted_conversations(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
    launch_requests: list[AgentLoopLaunchRequest],
) -> None:
    cid_turn_1 = str(uuid4())
    first = await http_client.post(
        "/api/v1/conversations",
        json={"content": "conv 1 turn 1", "client_message_id": cid_turn_1},
    )
    assert first.status_code == 202
    conv1_id = int(first.json()["conversation"]["id"])
    t1_id = int(first.json()["turn"]["id"])
    u1_id = int(first.json()["turn"]["request_message_id"])

    await _complete_turn_and_mark_idle(
        http_session_factory,
        conversation_id=conv1_id,
        turn_id=t1_id,
        request_message_id=u1_id,
    )

    cid_turn_2 = str(uuid4())
    second_turn = await http_client.post(
        "/api/v1/conversations",
        json={
            "conversation_id": str(conv1_id),
            "content": "conv 1 turn 2",
            "client_message_id": cid_turn_2,
        },
    )
    assert second_turn.status_code == 202
    t2_id = int(second_turn.json()["turn"]["id"])
    u2_id = int(second_turn.json()["turn"]["request_message_id"])
    assert second_turn.json()["turn"]["turn_no"] == "2"
    assert second_turn.json()["turn"]["parent_turn_id"] == str(t1_id)

    # Reusing a follow-up client_message_id (sequence_no != 1) with conversation_id=None -> 409 conflict
    conflict_seq = await http_client.post(
        "/api/v1/conversations",
        json={"content": "reuse turn 2 id as new conv", "client_message_id": cid_turn_2},
    )
    assert conflict_seq.status_code == 409
    assert conflict_seq.json()["error"]["code"] == "client_message_id_conflict"

    # Reusing conv1's client_message_id on conv2 -> 409 conflict
    conv2 = await http_client.post(
        "/api/v1/conversations",
        json={"content": "conv 2", "client_message_id": str(uuid4())},
    )
    assert conv2.status_code == 202
    conv2_id = int(conv2.json()["conversation"]["id"])
    await _complete_turn_and_mark_idle(
        http_session_factory,
        conversation_id=conv2_id,
        turn_id=int(conv2.json()["turn"]["id"]),
        request_message_id=int(conv2.json()["turn"]["request_message_id"]),
    )
    cross_conv_conflict = await http_client.post(
        "/api/v1/conversations",
        json={
            "conversation_id": str(conv2_id),
            "content": "cross conv reuse",
            "client_message_id": cid_turn_1,
        },
    )
    assert cross_conv_conflict.status_code == 409
    assert cross_conv_conflict.json()["error"]["code"] == "client_message_id_conflict"

    # Complete turn 2, delete conv1, then reuse cid_turn_1 with conversation_id=None -> 409 conflict
    await _complete_turn_and_mark_idle(
        http_session_factory,
        conversation_id=conv1_id,
        turn_id=t2_id,
        request_message_id=u2_id,
    )
    deleted = await http_client.delete(f"/api/v1/conversations/{conv1_id}")
    assert deleted.status_code == 204

    deleted_reuse = await http_client.post(
        "/api/v1/conversations",
        json={"content": "reuse deleted conv id", "client_message_id": cid_turn_1},
    )
    assert deleted_reuse.status_code == 409
    assert deleted_reuse.json()["error"]["code"] == "client_message_id_conflict"
    assert len(launch_requests) == 3


async def test_launcher_observes_committed_message_and_running_state(
    http_session_factory: AsyncSessionFactory,
    registered_user: None,
) -> None:
    del registered_user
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
        conversation_id=None,
        content="observe committed state",
        client_message_id=uuid4(),
    )

    assert await launcher.wait() == (True, True, True)


async def test_busy_quota_and_validation_errors_are_stable(
    http_client: AsyncClient,
) -> None:
    conversation_ids: list[str] = []
    for index in range(4):
        response = await http_client.post(
            "/api/v1/conversations",
            json={"content": f"run-{index}", "client_message_id": str(uuid4())},
        )
        assert response.status_code == 202
        conversation_ids.append(response.json()["conversation"]["id"])

    busy = await http_client.post(
        "/api/v1/conversations",
        json={
            "conversation_id": conversation_ids[0],
            "content": "again",
            "client_message_id": str(uuid4()),
        },
    )
    quota = await http_client.post(
        "/api/v1/conversations",
        json={"content": "quota", "client_message_id": str(uuid4())},
    )
    blank = await http_client.post(
        "/api/v1/conversations",
        json={"content": " ", "client_message_id": str(uuid4())},
    )
    invalid_uuid = await http_client.post(
        "/api/v1/conversations",
        json={"content": "valid", "client_message_id": "not-a-uuid"},
    )
    too_long = await http_client.post(
        "/api/v1/conversations",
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
    http_session_factory: AsyncSessionFactory,
) -> None:
    created = await http_client.post(
        "/api/v1/conversations",
        json={"content": "seed", "client_message_id": str(uuid4())},
    )
    assert created.status_code == 202
    conv_id = int(created.json()["conversation"]["id"])
    await _complete_turn_and_mark_idle(
        http_session_factory,
        conversation_id=conv_id,
        turn_id=int(created.json()["turn"]["id"]),
        request_message_id=int(created.json()["turn"]["request_message_id"]),
    )
    launch_requests.clear()

    first, second = await asyncio.gather(
        http_client.post(
            "/api/v1/conversations",
            json={
                "conversation_id": str(conv_id),
                "content": "first",
                "client_message_id": str(uuid4()),
            },
        ),
        http_client.post(
            "/api/v1/conversations",
            json={
                "conversation_id": str(conv_id),
                "content": "second",
                "client_message_id": str(uuid4()),
            },
        ),
    )

    assert sorted((first.status_code, second.status_code)) == [202, 409]
    assert len(launch_requests) == 1


async def test_concurrent_idempotent_new_conversation_submission_returns_one_turn(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
) -> None:
    client_message_id = str(uuid4())
    body = {"content": "same", "client_message_id": client_message_id}

    first, second = await asyncio.gather(
        http_client.post("/api/v1/conversations", json=body),
        http_client.post("/api/v1/conversations", json=body),
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["conversation"]["id"] == second.json()["conversation"]["id"]
    assert first.json()["turn"]["id"] == second.json()["turn"]["id"]
    assert len(launch_requests) == 1


async def test_concurrent_cross_conversation_submissions_respect_user_quota(
    http_session_factory: AsyncSessionFactory,
    recording_launcher: BaseAgentLoopLauncher,
    launch_requests: list[AgentLoopLaunchRequest],
    registered_user: None,
) -> None:
    del registered_user
    service = MessageSubmissionService(
        http_session_factory,
        recording_launcher,
        max_active_loops_per_user=1,
        max_message_length=32768,
        provider_name="openai_chat_completions",
        model_name="test-model",
    )
    barrier = asyncio.Barrier(2)

    async def submit(label: str) -> TurnSubmissionResult | AppError:
        await barrier.wait()
        try:
            return await service.submit(
                user_id=1,
                conversation_id=None,
                content=f"submit {label}",
                client_message_id=uuid4(),
            )
        except AppError as exc:
            return exc

    outcomes = await asyncio.gather(submit("first"), submit("second"))
    accepted = [
        outcome for outcome in outcomes if isinstance(outcome, TurnSubmissionResult)
    ]
    rejected = [outcome for outcome in outcomes if isinstance(outcome, AppError)]

    assert len(accepted) == 1
    assert len(rejected) == 1
    assert rejected[0].code == "agent_loop_quota_exceeded"
    assert len(launch_requests) == 1


async def test_launcher_failure_on_new_conversation_repairs_both_conversation_and_turn(
    http_client: AsyncClient,
    http_app: FastAPI,
    http_session_factory: AsyncSessionFactory,
) -> None:
    http_app.state.agent_loop_launcher = FailingLauncher()

    response = await http_client.post(
        "/api/v1/conversations",
        json={"content": "persist me", "client_message_id": str(uuid4())},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "agent_launcher_unavailable"
    async with http_session_factory() as session:
        conversations = await ConversationRepository(session).list_normal_for_user(
            1,
            cursor=None,
            limit=10,
        )
        assert len(conversations) == 1
        conversation = conversations[0]
        messages = await MessageRepository(session).list_normal_for_conversation(
            1,
            conversation.id,
            sequence_cursor=None,
            limit=10,
        )
        turns = await TurnRepository(session).list_active_for_conversation(
            1,
            conversation.id,
        )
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


async def test_idempotent_replay_after_completion_includes_final_message_and_idle_status(
    http_client: AsyncClient,
    launch_requests: list[AgentLoopLaunchRequest],
    http_session_factory: AsyncSessionFactory,
) -> None:
    client_id_1 = str(uuid4())
    first = await http_client.post(
        "/api/v1/conversations",
        json={"content": "first", "client_message_id": client_id_1},
    )
    assert first.status_code == 202
    conv_id = int(first.json()["conversation"]["id"])
    t1_id = int(first.json()["turn"]["id"])
    u1_id = int(first.json()["turn"]["request_message_id"])

    final_id = await _complete_turn_and_mark_idle(
        http_session_factory,
        conversation_id=conv_id,
        turn_id=t1_id,
        request_message_id=u1_id,
        reply_text="first reply",
    )

    replay = await http_client.post(
        "/api/v1/conversations",
        json={"content": "first", "client_message_id": client_id_1},
    )
    assert replay.status_code == 202
    replay_body = replay.json()
    assert replay_body["conversation"]["agent_status"] == "idle"
    assert replay_body["conversation"]["active_turn_id"] is None
    assert replay_body["turn"]["id"] == str(t1_id)
    assert replay_body["turn"]["turn_status"] == "completed"
    assert replay_body["turn"]["final_message"]["id"] == str(final_id)
    assert replay_body["turn"]["final_message"]["content"] == "first reply"
    assert len(launch_requests) == 1
