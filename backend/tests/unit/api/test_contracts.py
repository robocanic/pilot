"""P04 cursor, public schema, and OpenAPI contract tests."""

from datetime import UTC, datetime

import backend.app.api.errors as api_errors
import pytest
from backend.app.api.errors import ErrorEnvelopeRoute
from backend.app.common.config import Settings
from backend.app.db import ConversationCursor
from backend.app.main import create_app
from backend.app.schemas.common import (
    InvalidCursorError,
    decode_conversation_cursor,
    decode_message_cursor,
    encode_conversation_cursor,
    encode_message_cursor,
)
from backend.app.schemas.conversation import ConversationCreate, ConversationUpdate
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError


def test_opaque_cursor_round_trip_and_tamper_rejection() -> None:
    cursor = ConversationCursor(
        updated_at=datetime(2026, 7, 26, 12, 0, tzinfo=UTC),
        id=9_007_199_254_740_993,
    )
    encoded = encode_conversation_cursor(cursor)

    assert decode_conversation_cursor(encoded) == cursor
    assert decode_message_cursor(encode_message_cursor(42)) == 42
    assert "2026" not in encoded

    altered = f"{encoded[:-1]}{'A' if encoded[-1] != 'A' else 'B'}"
    with pytest.raises(InvalidCursorError):
        decode_conversation_cursor(altered)
    with pytest.raises(InvalidCursorError):
        decode_message_cursor("unsupported")


def test_title_is_trimmed_before_blank_and_length_validation() -> None:
    maximum_title = "x" * 500

    assert ConversationCreate(title=f"  {maximum_title}  ").title == maximum_title
    assert ConversationUpdate(title=f"\n{maximum_title}\t").title == maximum_title

    for model, title in (
        (ConversationCreate, "   "),
        (ConversationUpdate, "\n\t"),
        (ConversationCreate, f" {'x' * 501} "),
        (ConversationUpdate, f" {'x' * 501} "),
    ):
        with pytest.raises(ValidationError):
            model(title=title)


def test_openapi_exposes_only_frozen_public_http_contract(settings: Settings) -> None:
    schema = create_app(settings).openapi()
    paths = schema["paths"]

    assert set(paths) == {
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/bootstrap",
        "/api/v1/health/live",
        "/api/v1/health/ready",
        "/api/v1/conversations",
        "/api/v1/conversations/{conversation_id}",
        "/api/v1/conversations/{conversation_id}/messages",
    }
    components = schema["components"]["schemas"]
    bootstrap_properties = components["AuthenticatedBootstrapResponse"]["properties"]
    assert set(bootstrap_properties) == {"user", "csrf_token", "config"}
    serialized_schema = str(schema).casefold()
    assert "password_hash" not in serialized_schema
    assert "session_token" not in serialized_schema
    message_properties = components["MessageResponse"]["properties"]
    assert message_properties["id"]["type"] == "string"
    assert message_properties["conversation_id"]["type"] == "string"
    assert message_properties["sequence_no"]["type"] == "string"
    assert "provider_state" not in message_properties
    assert "metadata" not in message_properties

    submission = paths["/api/v1/conversations/{conversation_id}/messages"]["post"]
    assert submission["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/MessageSubmissionResponse"
    }
    for status_code in ("404", "409", "422", "429", "503"):
        assert submission["responses"][status_code]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorEnvelope"
        }


@pytest.mark.asyncio
async def test_unexpected_route_error_is_redacted_and_correlated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    router = APIRouter(route_class=ErrorEnvelopeRoute)
    log_calls: list[tuple[object, ...]] = []

    def record_error(message: object, *args: object) -> None:
        log_calls.append((message, *args))

    monkeypatch.setattr(api_errors._LOGGER, "error", record_error)

    @router.get("/api/v1/failure")
    async def fail() -> None:
        raise RuntimeError("private-provider-detail")

    app.include_router(router)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/api/v1/failure",
            headers={"X-Request-ID": "req_redaction"},
        )

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "req_redaction"
    assert response.json() == {
        "error": {
            "code": "internal_server_error",
            "message": "The request could not be completed.",
            "request_id": "req_redaction",
        }
    }
    assert "private-provider-detail" not in response.text
    assert "private-provider-detail" not in str(log_calls)
    assert "RuntimeError" in str(log_calls)
