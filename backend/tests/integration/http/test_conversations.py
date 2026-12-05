"""Conversation CRUD, isolation, cursor, and soft-delete integration."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from backend.app.agent import AgentStatus, TurnUsage
from backend.app.db import (
    AsyncSessionFactory,
    Conversation,
    ConversationRepository,
    CreateAssistantMessage,
    CreateConversation,
    CreateTurn,
    CreateUserMessage,
    Message,
    MessageRepository,
    RecordStatus,
    TurnRepository,
    UserRepository,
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


async def test_conversation_crud_pagination_and_cross_user_404(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    first = await http_client.post("/api/v1/conversations", json={})
    second = await http_client.post(
        "/api/v1/conversations",
        json={"title": "  Second  "},
    )
    assert first.status_code == 201
    assert second.status_code == 201
    first_id = first.json()["id"]
    second_id = second.json()["id"]
    assert second.json()["title"] == "Second"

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

    renamed = await http_client.patch(
        f"/api/v1/conversations/{first_id}",
        json={"title": "  Renamed  "},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renamed"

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
    for response in (
        await http_client.get("/api/v1/conversations/not-an-id"),
        await http_client.get("/api/v1/conversations/9999999999999999999"),
        await http_client.get("/api/v1/conversations?cursor=altered"),
        await http_client.post("/api/v1/conversations", json={"title": "   "}),
        await http_client.get("/api/v1/conversations?limit=101"),
    ):
        assert response.status_code == 422
        assert set(response.json()) == {"error"}
        assert response.json()["error"]["request_id"].startswith("req_")


async def test_recalculated_cursor_checksum_cannot_bypass_database_boundaries(
    http_client: AsyncClient,
) -> None:
    conversation_id = int(
        (await http_client.post("/api/v1/conversations", json={})).json()["id"]
    )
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
    oversized_sequence = _recalculated_cursor(
        {
            "version": 1,
            "kind": "message",
            "sequence_no": 9_223_372_036_854_775_808,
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
            f"/api/v1/conversations/{conversation_id}/messages",
            params={"cursor": oversized_sequence},
        ),
    )

    for response in responses:
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_cursor"


async def test_delete_soft_deletes_messages_atomically_and_hides_resource(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    created = await http_client.post("/api/v1/conversations", json={})
    conversation_id = int(created.json()["id"])
    async with session_scope(http_session_factory) as session:
        conversations = ConversationRepository(session)
        messages = MessageRepository(session)
        await UserRepository(session).lock_normal_by_id(1)
        await conversations.lock_normal_for_user(1, conversation_id)
        message = await messages.create_user(
            1,
            conversation_id,
            CreateUserMessage(
                sequence_no=1,
                content="before delete",
                client_message_id=UUID("8f5f75f6-b5a4-43f4-9720-13209efbf399"),
            ),
        )
        original_message_updated_at = message.updated_at

    deleted = await http_client.delete(f"/api/v1/conversations/{conversation_id}")
    assert deleted.status_code == 204
    hidden_conversation = await http_client.get(
        f"/api/v1/conversations/{conversation_id}"
    )
    hidden_messages = await http_client.get(
        f"/api/v1/conversations/{conversation_id}/messages"
    )
    assert hidden_conversation.status_code == 404
    assert hidden_messages.status_code == 404

    async with http_session_factory() as session:
        conversation_model = await session.scalar(
            select(Conversation).where(Conversation.id == conversation_id)
        )
        message_model = await session.scalar(select(Message).where(Message.id == message.id))
    assert conversation_model is not None
    assert message_model is not None
    assert conversation_model.status is RecordStatus.DELETED
    assert message_model.status is RecordStatus.DELETED
    assert message_model.updated_at > original_message_updated_at


async def test_running_conversation_cannot_be_deleted(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    created = await http_client.post("/api/v1/conversations", json={})
    conversation_id = int(created.json()["id"])
    async with http_session_factory.begin() as session:
        await session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(agent_status=AgentStatus.RUNNING)
        )

    response = await http_client.delete(f"/api/v1/conversations/{conversation_id}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conversation_agent_busy"


async def test_conversation_cursor_is_stable_when_timestamps_match(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    ids: list[str] = []
    for title in ("One", "Two", "Three"):
        response = await http_client.post("/api/v1/conversations", json={"title": title})
        ids.append(response.json()["id"])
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


async def test_list_conversation_turns_enforces_isolation_and_aggregates_total_usage(
    http_client: AsyncClient,
    http_app: FastAPI,
    http_session_factory: AsyncSessionFactory,
) -> None:
    created = await http_client.post("/api/v1/conversations", json={"title": "Turns"})
    assert created.status_code == 201
    conv_id = int(created.json()["id"])

    empty = await http_client.get(f"/api/v1/conversations/{conv_id}/turns")
    assert empty.status_code == 200
    assert empty.json() == {"items": [], "total_usage": None}

    async with session_scope(http_session_factory) as session:
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        u1 = await messages.create_user(
            1,
            conv_id,
            CreateUserMessage(sequence_no=1, content="q1", client_message_id=uuid4()),
        )
        t1 = await turns.create_running(
            1,
            conv_id,
            CreateTurn(
                turn_no=1,
                parent_turn_id=None,
                request_message_id=u1.id,
                attempt_no=1,
                is_active=True,
                provider="openai_chat_completions",
                model="test-model",
            ),
        )
        # Running turn with no usage yet must produce total_usage=None (never {0,0,0})

    no_usage_resp = await http_client.get(f"/api/v1/conversations/{conv_id}/turns")
    assert no_usage_resp.status_code == 200
    assert len(no_usage_resp.json()["items"]) == 1
    assert no_usage_resp.json()["items"][0]["usage"] is None
    assert no_usage_resp.json()["total_usage"] is None

    async with session_scope(http_session_factory) as session:
        messages = MessageRepository(session)
        turns = TurnRepository(session)
        a1 = await messages.create_assistant(
            1,
            conv_id,
            CreateAssistantMessage(
                sequence_no=2,
                request_message_id=u1.id,
                turn_id=t1.id,
                content="a1",
            ),
        )
        await turns.record_model_step(
            1,
            conv_id,
            t1.id,
            first_token_at=None,
            step_usage=TurnUsage(input_tokens=10, output_tokens=4, total_tokens=14),
        )
        await turns.mark_completed(
            1,
            conv_id,
            t1.id,
            final_message_id=a1.id,
            first_token_at=None,
        )
        u2 = await messages.create_user(
            1,
            conv_id,
            CreateUserMessage(sequence_no=3, content="q2", client_message_id=uuid4()),
        )
        t2 = await turns.create_running(
            1,
            conv_id,
            CreateTurn(
                turn_no=2,
                parent_turn_id=t1.id,
                request_message_id=u2.id,
                attempt_no=1,
                is_active=True,
                provider="openai_chat_completions",
                model="test-model",
            ),
        )
        a2 = await messages.create_assistant(
            1,
            conv_id,
            CreateAssistantMessage(
                sequence_no=4,
                request_message_id=u2.id,
                turn_id=t2.id,
                content="a2",
            ),
        )
        await turns.record_model_step(
            1,
            conv_id,
            t2.id,
            first_token_at=None,
            step_usage=TurnUsage(input_tokens=20, output_tokens=8, total_tokens=28),
        )
        await turns.mark_completed(
            1,
            conv_id,
            t2.id,
            final_message_id=a2.id,
            first_token_at=None,
        )

    resp = await http_client.get(f"/api/v1/conversations/{conv_id}/turns")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 2
    assert [item["turn_no"] for item in body["items"]] == ["1", "2"]
    assert body["items"][0]["parent_turn_id"] is None
    assert body["items"][1]["parent_turn_id"] == body["items"][0]["id"]
    assert body["items"][0]["final_message_id"] == str(a1.id)
    assert body["items"][1]["final_message_id"] == str(a2.id)
    assert body["total_usage"] == {
        "input_tokens": 30,
        "output_tokens": 12,
        "total_tokens": 42,
    }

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
        hidden = await other_client.get(f"/api/v1/conversations/{conv_id}/turns")
        missing = await other_client.get("/api/v1/conversations/999999/turns")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json()["error"]["code"] == missing.json()["error"]["code"]
