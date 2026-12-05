"""Conversation CRUD, F8 Turn reverse pagination, single-turn, and batch step-message integration."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from backend.app.agent import PersistedToolCall, ToolCallFunction, TurnUsage
from backend.app.db import (
    AsyncSessionFactory,
    Conversation,
    ConversationRepository,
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
    session_scope,
)
from backend.tests.support.users import ensure_test_user
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

pytestmark = pytest.mark.asyncio


def _recalculated_cursor(payload: dict[str, object]) -> str:
    encoded_payload = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode()
    checksum = hashlib.sha256(encoded_payload).digest()

    def encode(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")

    return f"{encode(encoded_payload)}.{encode(checksum)}"


async def _submit_new_conversation(
    client: AsyncClient,
    *,
    content: str = "hello",
    title: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "content": content,
        "client_message_id": str(uuid4()),
    }
    if title is not None:
        payload["title"] = title
    response = await client.post("/api/v1/conversations", json=payload)
    assert response.status_code == 202
    data: dict[str, object] = response.json()
    return data


async def _mark_idle(
    session_factory: AsyncSessionFactory,
    *,
    user_id: int,
    conversation_id: int,
    turn_id: int,
    request_message_id: int,
    reply_text: str = "done",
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


async def test_conversation_crud_pagination_active_turn_and_cross_user_404(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    first = await _submit_new_conversation(http_client, content="first prompt")
    first_conv = first["conversation"]
    first_turn = first["turn"]
    assert isinstance(first_conv, dict) and isinstance(first_turn, dict)
    first_id = str(first_conv["id"])
    assert first_conv["title"] == "first prompt"
    assert first_conv["active_turn_id"] == first_turn["id"]
    assert "events_url" not in first_conv

    second = await _submit_new_conversation(
        http_client,
        content="second prompt",
        title="  Second  ",
    )
    second_conv = second["conversation"]
    assert isinstance(second_conv, dict)
    second_id = str(second_conv["id"])
    assert second_conv["title"] == "Second"

    first_page = await http_client.get("/api/v1/conversations?limit=1")
    assert first_page.status_code == 200
    assert len(first_page.json()["items"]) == 1
    cursor = first_page.json()["next_cursor"]
    assert isinstance(cursor, str)
    next_page = await http_client.get(
        "/api/v1/conversations",
        params={"limit": 1, "cursor": cursor},
    )
    assert next_page.status_code == 200
    returned_ids = {
        first_page.json()["items"][0]["id"],
        next_page.json()["items"][0]["id"],
    }
    assert returned_ids == {first_id, second_id}
    assert next_page.json()["next_cursor"] is None

    detail = await http_client.get(f"/api/v1/conversations/{first_id}")
    assert detail.status_code == 200
    assert detail.json()["active_turn_id"] == first_turn["id"]
    assert "events_url" not in detail.json()

    renamed = await http_client.patch(
        f"/api/v1/conversations/{first_id}",
        json={"title": "  Renamed  "},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renamed"
    assert renamed.json()["active_turn_id"] == first_turn["id"]

    await _mark_idle(
        http_session_factory,
        user_id=1,
        conversation_id=int(first_id),
        turn_id=int(str(first_turn["id"])),
        request_message_id=int(str(first_turn["request_message_id"])),
    )
    idle_detail = await http_client.get(f"/api/v1/conversations/{first_id}")
    assert idle_detail.status_code == 200
    assert idle_detail.json()["agent_status"] == "idle"
    assert idle_detail.json()["active_turn_id"] is None

    async with session_scope(http_session_factory) as session:
        other = await ensure_test_user(
            session,
            user_id=2,
            display_name="Other",
        )
        other_conversation = await ConversationRepository(session).create_for_user(
            other.id,
            CreateConversation(title="Private"),
        )
    hidden = await http_client.get(
        f"/api/v1/conversations/{other_conversation.id}",
    )
    missing = await http_client.get("/api/v1/conversations/999999")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["error"]["code"] == missing.json()["error"]["code"]


async def test_invalid_id_cursor_and_title_use_unified_422(
    http_client: AsyncClient,
) -> None:
    submitted = await _submit_new_conversation(http_client, content="valid")
    conv = submitted["conversation"]
    assert isinstance(conv, dict)
    conv_id = str(conv["id"])

    for response in (
        await http_client.get("/api/v1/conversations/not-an-id"),
        await http_client.get("/api/v1/conversations/9999999999999999999"),
        await http_client.get("/api/v1/conversations?cursor=altered"),
        await http_client.post(
            "/api/v1/conversations",
            json={"content": "hi", "client_message_id": str(uuid4()), "title": "   "},
        ),
        await http_client.post(
            "/api/v1/conversations",
            json={
                "conversation_id": conv_id,
                "content": "hi",
                "client_message_id": str(uuid4()),
                "title": "disallowed",
            },
        ),
        await http_client.get("/api/v1/conversations?limit=101"),
        await http_client.get(f"/api/v1/conversations/{conv_id}/turns?limit=51"),
        await http_client.get(f"/api/v1/conversations/{conv_id}/turns?cursor=altered"),
        await http_client.get(f"/api/v1/conversations/{conv_id}/messages"),
        await http_client.get(
            f"/api/v1/conversations/{conv_id}/messages",
            params=[("turn_id", str(idx)) for idx in range(1, 52)],
        ),
    ):
        assert response.status_code == 422
        assert set(response.json()) == {"error"}
        assert response.json()["error"]["request_id"].startswith("req_")


async def test_recalculated_cursor_checksum_cannot_bypass_database_boundaries(
    http_client: AsyncClient,
) -> None:
    submitted = await _submit_new_conversation(http_client, content="cursor test")
    conv = submitted["conversation"]
    assert isinstance(conv, dict)
    conversation_id = int(str(conv["id"]))
    oversized_conversation = _recalculated_cursor(
        {
            "version": 1,
            "kind": "conversation",
            "updated_at": "2026-07-26T12:00:00Z",
            "id": 9_223_372_036_854_775_808,
        }
    )
    naive_datetime = _recalculated_cursor(
        {
            "version": 1,
            "kind": "conversation",
            "updated_at": "2026-07-26T12:00:00",
            "id": 1,
        }
    )
    oversized_turn = _recalculated_cursor(
        {
            "version": 1,
            "kind": "turn",
            "before_turn_no": 9_223_372_036_854_775_808,
        }
    )

    responses = (
        await http_client.get(
            "/api/v1/conversations",
            params={"cursor": oversized_conversation},
        ),
        await http_client.get(
            "/api/v1/conversations",
            params={"cursor": naive_datetime},
        ),
        await http_client.get(
            f"/api/v1/conversations/{conversation_id}/turns",
            params={"cursor": oversized_turn},
        ),
    )

    for response in responses:
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_cursor"


async def test_delete_soft_deletes_turns_and_messages_atomically_and_hides_resource(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    submitted = await _submit_new_conversation(http_client, content="before delete")
    conv = submitted["conversation"]
    turn = submitted["turn"]
    assert isinstance(conv, dict) and isinstance(turn, dict)
    conversation_id = int(str(conv["id"]))
    turn_id = int(str(turn["id"]))
    request_message_id = int(str(turn["request_message_id"]))

    await _mark_idle(
        http_session_factory,
        user_id=1,
        conversation_id=conversation_id,
        turn_id=turn_id,
        request_message_id=request_message_id,
    )
    async with http_session_factory() as session:
        msg_before = await session.scalar(
            select(Message).where(Message.id == request_message_id)
        )
        assert msg_before is not None
        original_message_updated_at = msg_before.updated_at

    deleted = await http_client.delete(f"/api/v1/conversations/{conversation_id}")
    assert deleted.status_code == 204
    hidden_conversation = await http_client.get(
        f"/api/v1/conversations/{conversation_id}"
    )
    hidden_turns = await http_client.get(
        f"/api/v1/conversations/{conversation_id}/turns"
    )
    hidden_turn = await http_client.get(
        f"/api/v1/conversations/{conversation_id}/turns/{turn_id}"
    )
    hidden_messages = await http_client.get(
        f"/api/v1/conversations/{conversation_id}/messages",
        params={"turn_id": str(turn_id)},
    )
    assert hidden_conversation.status_code == 404
    assert hidden_turns.status_code == 404
    assert hidden_turn.status_code == 404
    assert hidden_messages.status_code == 404

    async with http_session_factory() as session:
        conversation_model = await session.scalar(
            select(Conversation).where(Conversation.id == conversation_id)
        )
        turn_model = await session.scalar(select(Turn).where(Turn.id == turn_id))
        message_model = await session.scalar(
            select(Message).where(Message.id == request_message_id)
        )
    assert conversation_model is not None
    assert turn_model is not None
    assert message_model is not None
    assert conversation_model.status is RecordStatus.DELETED
    assert turn_model.status is RecordStatus.DELETED
    assert message_model.status is RecordStatus.DELETED
    assert message_model.updated_at > original_message_updated_at


async def test_running_conversation_cannot_be_deleted(
    http_client: AsyncClient,
) -> None:
    submitted = await _submit_new_conversation(http_client, content="still running")
    conv = submitted["conversation"]
    assert isinstance(conv, dict)
    conversation_id = str(conv["id"])

    response = await http_client.delete(f"/api/v1/conversations/{conversation_id}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conversation_agent_busy"


async def test_conversation_cursor_is_stable_when_timestamps_match(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    ids: list[str] = []
    for title in ("One", "Two", "Three"):
        submitted = await _submit_new_conversation(
            http_client,
            content=f"prompt {title}",
            title=title,
        )
        conv = submitted["conversation"]
        assert isinstance(conv, dict)
        ids.append(str(conv["id"]))
    shared_time = datetime(2026, 7, 26, 12, 0, tzinfo=UTC)
    async with http_session_factory.begin() as session:
        await session.execute(update(Conversation).values(updated_at=shared_time))

    seen: list[str] = []
    cursor: str | None = None
    while True:
        response = await http_client.get(
            "/api/v1/conversations",
            params={
                "limit": 1,
                **({"cursor": cursor} if cursor is not None else {}),
            },
        )
        seen.append(response.json()["items"][0]["id"])
        cursor = response.json()["next_cursor"]
        if cursor is None:
            break

    assert seen == list(reversed(ids))


async def test_turns_reverse_pagination_single_turn_and_batch_step_messages(
    http_client: AsyncClient,
    http_app: FastAPI,
    http_session_factory: AsyncSessionFactory,
) -> None:
    # Create a conversation with 25 turns (24 completed, 25th running) to verify 3-page pagination.
    async with session_scope(http_session_factory) as session:
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        conv = await conversations.create_for_user(
            1,
            CreateConversation(title="Paginated Turns"),
        )
        conv_id = conv.id
        other_conv = await conversations.create_for_user(
            1,
            CreateConversation(title="Other Conv"),
        )
        other_u = await messages.create_user(
            1,
            other_conv.id,
            CreateUserMessage(sequence_no=1, content="other", client_message_id=uuid4()),
        )
        other_turn = await turns.create_running(
            1,
            other_conv.id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=other_u.id,
                provider="openai_chat_completions",
                model="test-model",
            ),
        )
        await messages.create_assistant(
            1,
            other_conv.id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=other_u.id,
                turn_id=other_turn.id,
                content="other-secret",
            ),
        )

        seq = 0
        parent_id: int | None = None
        turn_ids: list[int] = []
        turn_1_step_ids: list[str] = []
        for turn_no in range(1, 26):
            seq += 1
            u = await messages.create_user(
                1,
                conv_id,
                CreateUserMessage(
                    sequence_no=seq,
                    content=f"question-{turn_no}",
                    client_message_id=uuid4(),
                ),
            )
            t = await turns.create_running(
                1,
                conv_id,
                CreateTurn(
                    turn_no=turn_no,
                    parent_turn_id=parent_id,
                    request_message_id=u.id,
                    provider="openai_chat_completions",
                    model="test-model",
                ),
            )
            turn_ids.append(t.id)
            parent_id = t.id
            if turn_no == 1:
                seq += 1
                a_tool = await messages.create_assistant(
                    1,
                    conv_id,
                    CreateAssistantMessage(
                        sequence_no=seq,
                        request_message_id=u.id,
                        turn_id=t.id,
                        tool_calls=(
                            PersistedToolCall(
                                id="call_1",
                                function=ToolCallFunction(
                                    name="echo",
                                    arguments='{"value":"hi"}',
                                ),
                            ),
                        ),
                    ),
                )
                seq += 1
                tool_res = await messages.create_tool(
                    1,
                    conv_id,
                    CreateToolMessage(
                        sequence_no=seq,
                        request_message_id=u.id,
                        turn_id=t.id,
                        tool_call_id="call_1",
                        content='{"ok":true}',
                    ),
                )
                turn_1_step_ids.extend([str(a_tool.id), str(tool_res.id)])
            if turn_no < 25:
                seq += 1
                final = await messages.create_assistant(
                    1,
                    conv_id,
                    CreateAssistantMessage(
                        sequence_no=seq,
                        request_message_id=u.id,
                        turn_id=t.id,
                        content=f"answer-{turn_no}",
                    ),
                )
                if turn_no == 1:
                    turn_1_step_ids.append(str(final.id))
                await turns.record_model_step(
                    1,
                    conv_id,
                    t.id,
                    first_token_at=None,
                    step_usage=TurnUsage(input_tokens=10, output_tokens=5, total_tokens=15),
                )
                await turns.mark_completed(
                    1,
                    conv_id,
                    t.id,
                    final_message_id=final.id,
                    first_token_at=None,
                )
        await conversations.mark_running(1, conv_id)

    # Page 1: turns 16..25
    p1 = await http_client.get(f"/api/v1/conversations/{conv_id}/turns", params={"limit": 10})
    assert p1.status_code == 200
    body1 = p1.json()
    assert "total_usage" not in body1
    assert [int(item["turn_no"]) for item in body1["items"]] == list(range(16, 26))
    assert "has_more" not in body1
    assert isinstance(body1["next_cursor"], str)
    assert body1["active_turn_id"] == str(turn_ids[-1])
    assert body1["items"][-1]["final_message"] is None
    assert body1["items"][-1]["user_message"]["content"] == "question-25"
    assert body1["items"][0]["final_message"]["content"] == "answer-16"
    assert (
        body1["items"][0]["events_url"]
        == f"/api/v1/conversations/{conv_id}/turns/{turn_ids[15]}/events"
    )

    # Page 2: turns 6..15
    p2 = await http_client.get(
        f"/api/v1/conversations/{conv_id}/turns",
        params={"limit": 10, "cursor": body1["next_cursor"]},
    )
    assert p2.status_code == 200
    body2 = p2.json()
    assert [int(item["turn_no"]) for item in body2["items"]] == list(range(6, 16))
    assert "has_more" not in body2
    assert isinstance(body2["next_cursor"], str)

    # Page 3: turns 1..5
    p3 = await http_client.get(
        f"/api/v1/conversations/{conv_id}/turns",
        params={"limit": 10, "cursor": body2["next_cursor"]},
    )
    assert p3.status_code == 200
    body3 = p3.json()
    assert [int(item["turn_no"]) for item in body3["items"]] == list(range(1, 6))
    assert "has_more" not in body3
    assert body3["next_cursor"] is None

    # Single turn endpoint
    single = await http_client.get(
        f"/api/v1/conversations/{conv_id}/turns/{turn_ids[0]}"
    )
    assert single.status_code == 200
    assert single.json()["id"] == str(turn_ids[0])
    assert single.json()["user_message"]["content"] == "question-1"
    assert single.json()["final_message"]["content"] == "answer-1"

    wrong_conv_turn = await http_client.get(
        f"/api/v1/conversations/{conv_id}/turns/{other_turn.id}"
    )
    assert wrong_conv_turn.status_code == 404

    # Batch step messages: returns ordered assistant+tool messages, dedupes turn_id, isolates other conv
    batch = await http_client.get(
        f"/api/v1/conversations/{conv_id}/messages",
        params=[
            ("turn_id", str(turn_ids[0])),
            ("turn_id", str(turn_ids[0])),
            ("turn_id", str(turn_ids[1])),
            ("turn_id", str(other_turn.id)),
        ],
    )
    assert batch.status_code == 200
    batch_items = batch.json()["items"]
    assert [item["id"] for item in batch_items[:3]] == turn_1_step_ids
    assert batch_items[3]["turn_id"] == str(turn_ids[1])
    assert batch_items[3]["content"] == "answer-2"
    assert all(item["content"] != "other-secret" for item in batch_items)
    assert [int(item["sequence_no"]) for item in batch_items] == sorted(
        int(item["sequence_no"]) for item in batch_items
    )

    cross_only = await http_client.get(
        f"/api/v1/conversations/{conv_id}/messages",
        params={"turn_id": str(other_turn.id)},
    )
    assert cross_only.status_code == 200
    assert cross_only.json() == {"items": []}

    # Cross-user tenant isolation
    async with AsyncClient(
        transport=ASGITransport(app=http_app),
        base_url="http://testserver",
        headers={"Origin": "http://127.0.0.1:8000"},
    ) as other_client:
        registered = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": "other-turns@example.com",
                "display_name": "Other Turns User",
                "password": "correct horse battery staple",
            },
        )
        assert registered.status_code == 201
        hidden_turns = await other_client.get(f"/api/v1/conversations/{conv_id}/turns")
        hidden_single = await other_client.get(
            f"/api/v1/conversations/{conv_id}/turns/{turn_ids[0]}"
        )
        hidden_msgs = await other_client.get(
            f"/api/v1/conversations/{conv_id}/messages",
            params={"turn_id": str(turn_ids[0])},
        )
        missing = await other_client.get("/api/v1/conversations/999999/turns")
        assert hidden_turns.status_code == 404
        assert hidden_single.status_code == 404
        assert hidden_msgs.status_code == 404
        assert missing.status_code == 404
        assert hidden_turns.json()["error"]["code"] == missing.json()["error"]["code"]
