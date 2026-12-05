"""P04 cursor, public schema, and OpenAPI contract tests."""

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import backend.app.api.errors as api_errors
import pytest
from backend.app.agent import MessageRole, TurnStatus, TurnUsage
from backend.app.api.errors import ErrorEnvelopeRoute
from backend.app.common.config import Settings
from backend.app.common.provider import CompatibilityProfile
from backend.app.db import ConversationCursor, MessageRecord, RecordStatus
from backend.app.main import create_app
from backend.app.schemas import (
    AgentEventEnvelope,
    LoopCompletedData,
    LoopFailedData,
    MessagePersistedData,
    TurnUsageResponse,
)
from backend.app.schemas.common import (
    InvalidCursorError,
    decode_conversation_cursor,
    decode_message_cursor,
    encode_conversation_cursor,
    encode_message_cursor,
)
from backend.app.schemas.conversation import ConversationCreate, ConversationUpdate
from backend.app.schemas.message import (
    MessageListResponse,
    MessageResponse,
    MessageSubmissionResponse,
)
from backend.app.schemas.provider import ProviderProfileCapabilities
from backend.app.schemas.turn import TurnError, TurnListResponse, TurnResponse
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import TypeAdapter, ValidationError

CONTRACTS = Path("docs/contracts/phase1")


def _load_json(name: str) -> dict[str, object]:
    return TypeAdapter(dict[str, object]).validate_json(
        (CONTRACTS / name).read_text(encoding="utf-8")
    )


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
        "/api/v1/conversations/{conversation_id}/turns",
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


def test_sse_envelope_requires_positive_turn_id_and_forbids_tool_usage() -> None:
    sse_golden = _load_json("sse-golden.json")
    trace_golden = _load_json("agent-trace-golden.json")

    envelope = AgentEventEnvelope.model_validate(sse_golden["assistant_persisted"])
    assert envelope.turn_id == "789"
    assert isinstance(envelope.data, MessagePersistedData)
    assert envelope.data.message.turn_id == "789"
    expected_usage = TurnUsageResponse(
        input_tokens=120,
        output_tokens=45,
        total_tokens=165,
    )
    assert envelope.data.usage == expected_usage
    assert (
        TurnUsageResponse.from_domain(
            TurnUsage(input_tokens=120, output_tokens=45, total_tokens=165)
        )
        == expected_usage
    )

    assistant_without_usage = deepcopy(sse_golden["assistant_persisted"])
    assert isinstance(assistant_without_usage, dict)
    assistant_data = assistant_without_usage["data"]
    assert isinstance(assistant_data, dict)
    assistant_data["usage"] = None
    validated_no_usage = AgentEventEnvelope.model_validate(assistant_without_usage)
    assert isinstance(validated_no_usage.data, MessagePersistedData)
    assert validated_no_usage.data.usage is None

    tool_envelope = AgentEventEnvelope.model_validate(sse_golden["tool_persisted"])
    assert tool_envelope.turn_id == "789"
    assert isinstance(tool_envelope.data, MessagePersistedData)
    assert tool_envelope.data.usage is None

    completed = AgentEventEnvelope.model_validate(sse_golden["loop_completed"])
    assert isinstance(completed.data, LoopCompletedData)
    assert completed.data.final_message_id == "459"
    assert completed.data.usage == expected_usage

    failed = AgentEventEnvelope.model_validate(sse_golden["loop_failed"])
    assert isinstance(failed.data, LoopFailedData)
    assert failed.data.usage is None

    failed_with_usage = deepcopy(sse_golden["loop_failed"])
    assert isinstance(failed_with_usage, dict)
    failed_data = failed_with_usage["data"]
    assert isinstance(failed_data, dict)
    failed_data["usage"] = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
    validated_failed = AgentEventEnvelope.model_validate(failed_with_usage)
    assert isinstance(validated_failed.data, LoopFailedData)
    assert validated_failed.data.usage == TurnUsageResponse(
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
    )

    trace_events = trace_golden["events"]
    assert isinstance(trace_events, list)
    for event_payload in trace_events:
        AgentEventEnvelope.model_validate(event_payload)

    stream_reset = sse_golden["stream_reset"]
    assert isinstance(stream_reset, dict)
    for invalid_turn_id in ("0", "", "abc", "-1"):
        with pytest.raises(ValidationError):
            AgentEventEnvelope.model_validate({**stream_reset, "turn_id": invalid_turn_id})

    missing_turn = deepcopy(stream_reset)
    del missing_turn["turn_id"]
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(missing_turn)

    bad_public_message_turn = deepcopy(sse_golden["assistant_persisted"])
    assert isinstance(bad_public_message_turn, dict)
    bad_public_data = bad_public_message_turn["data"]
    assert isinstance(bad_public_data, dict)
    bad_public_msg = bad_public_data["message"]
    assert isinstance(bad_public_msg, dict)
    bad_public_msg["turn_id"] = "0"
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(bad_public_message_turn)

    bad_tool = deepcopy(sse_golden["tool_persisted"])
    assert isinstance(bad_tool, dict)
    bad_tool_data = bad_tool["data"]
    assert isinstance(bad_tool_data, dict)
    bad_tool_data["usage"] = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(bad_tool)

    with pytest.raises(ValidationError):
        TurnUsageResponse(input_tokens=-1, output_tokens=0, total_tokens=0)


def test_http_turn_list_and_message_accepted_match_golden() -> None:
    http_golden = _load_json("http-golden.json")

    message_list = MessageListResponse.model_validate(http_golden["message_list"])
    assert len(message_list.items) == 1
    assert message_list.items[0].turn_id is None

    turns = TurnListResponse.model_validate(http_golden["turn_list"])
    assert len(turns.items) == 1
    assert turns.items[0].turn_status is TurnStatus.COMPLETED
    assert turns.total_usage == TurnUsageResponse(
        input_tokens=120,
        output_tokens=45,
        total_tokens=165,
    )
    assert turns.model_dump(mode="json") == http_golden["turn_list"]

    submission = MessageSubmissionResponse.model_validate(http_golden["message_accepted"])
    assert submission.turn.request_message_id == submission.user_message.id
    assert submission.turn.turn_status is TurnStatus.RUNNING
    assert submission.user_message.turn_id is None
    assert submission.model_dump(mode="json") == http_golden["message_accepted"]

    failed_turn = TurnResponse(
        id="790",
        conversation_id="123",
        turn_no="2",
        parent_turn_id="789",
        request_message_id="460",
        attempt_no=1,
        is_active=True,
        turn_status=TurnStatus.FAILED,
        final_message_id=None,
        provider="openai_chat_completions",
        model="scripted-test-model",
        model_calls=1,
        tool_calls=0,
        usage=None,
        error=TurnError(code="agent_execution_failed", message="Agent execution failed."),
        started_at=datetime(2026, 7, 25, 12, 0, 0, tzinfo=UTC),
        first_token_at=None,
        finished_at=datetime(2026, 7, 25, 12, 0, 2, tzinfo=UTC),
    )
    assert failed_turn.error == TurnError(
        code="agent_execution_failed",
        message="Agent execution failed.",
    )

    record = MessageRecord(
        id=457,
        user_id=1,
        conversation_id=123,
        sequence_no=2,
        role=MessageRole.ASSISTANT,
        content="hi",
        tool_calls=None,
        tool_call_id=None,
        request_message_id=456,
        client_message_id=None,
        provider_state=None,
        metadata={},
        status=RecordStatus.NORMAL,
        created_at=datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC),
        updated_at=datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC),
    )
    assert MessageResponse.from_record(record).turn_id is None
    assert MessageResponse.from_record(record, turn_id=789).turn_id == "789"

    with pytest.raises(ValidationError):
        TurnResponse.model_validate({**failed_turn.model_dump(), "attempt_no": 0})
    with pytest.raises(ValidationError):
        TurnResponse.model_validate({**failed_turn.model_dump(), "model_calls": -1})
    with pytest.raises(ValidationError):
        TurnResponse.model_validate({**failed_turn.model_dump(), "tool_calls": -1})
    with pytest.raises(ValidationError):
        TurnResponse.model_validate({**failed_turn.model_dump(), "extra_field": True})


def test_provider_profile_capabilities_exposes_supports_stream_usage() -> None:
    with pytest.raises(ValidationError):
        ProviderProfileCapabilities.model_validate(
            {
                "profile": CompatibilityProfile.CUSTOM,
                "supports_streaming": True,
                "supports_function_tools": True,
                "supports_reasoning_continuation": False,
                "allowed_request_parameters": frozenset({"messages", "model", "stream"}),
                "allowed_provider_state_fields": frozenset(),
                "unsupported_optional_parameters": frozenset(),
            }
        )

    disabled_caps = ProviderProfileCapabilities(
        profile=CompatibilityProfile.CUSTOM,
        supports_streaming=True,
        supports_function_tools=True,
        supports_reasoning_continuation=False,
        supports_stream_usage=False,
        allowed_request_parameters=frozenset({"messages", "model", "stream"}),
        allowed_provider_state_fields=frozenset(),
        unsupported_optional_parameters=frozenset(),
    )
    assert disabled_caps.supports_stream_usage is False

    enabled_caps = ProviderProfileCapabilities(
        profile=CompatibilityProfile.OPENAI,
        supports_streaming=True,
        supports_function_tools=True,
        supports_reasoning_continuation=False,
        supports_stream_usage=True,
        allowed_request_parameters=frozenset({"messages", "model", "stream"}),
        allowed_provider_state_fields=frozenset(),
        unsupported_optional_parameters=frozenset(),
    )
    assert enabled_caps.supports_stream_usage is True
