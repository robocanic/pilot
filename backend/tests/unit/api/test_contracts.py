"""F8 cursor, public schema, and OpenAPI contract tests."""

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import backend.app.api.errors as api_errors
import pytest
from backend.app.agent import MessageRole, TurnStatus, TurnUsage
from backend.app.api.errors import ErrorEnvelopeRoute
from backend.app.common.config import Settings
from backend.app.common.provider import CompatibilityProfile
from backend.app.db import ConversationCursor, MessageRecord, RecordStatus
from backend.app.schemas import (
    AgentEventEnvelope,
    LoopCompletedData,
    LoopFailedData,
    MessagePersistedData,
    TurnUsageResponse,
)
from backend.app.schemas.common import (
    DEFAULT_TURN_PAGE_SIZE,
    MAX_TURN_PAGE_SIZE,
    InvalidCursorError,
    decode_conversation_cursor,
    decode_turn_cursor,
    encode_conversation_cursor,
    encode_turn_cursor,
)
from backend.app.schemas.conversation import (
    ConversationResponse,
    ConversationSubmitRequest,
    ConversationUpdate,
)
from backend.app.schemas.provider import ProviderProfileCapabilities
from backend.app.schemas.turn import (
    TurnError,
    TurnListResponse,
    TurnMessagesResponse,
    TurnResponse,
    TurnStepMessageResponse,
    TurnSubmissionResponse,
    TurnUserMessageResponse,
)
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
    encoded_conv = encode_conversation_cursor(cursor)
    encoded_turn = encode_turn_cursor(42)

    assert DEFAULT_TURN_PAGE_SIZE == 20
    assert MAX_TURN_PAGE_SIZE == 50
    assert decode_conversation_cursor(encoded_conv) == cursor
    assert decode_turn_cursor(encoded_turn) == 42
    assert "2026" not in encoded_conv

    altered = f"{encoded_turn[:-1]}{'A' if encoded_turn[-1] != 'A' else 'B'}"
    with pytest.raises(InvalidCursorError):
        decode_turn_cursor(altered)
    with pytest.raises(InvalidCursorError):
        decode_turn_cursor(encoded_conv)
    with pytest.raises(InvalidCursorError):
        decode_turn_cursor("unsupported")
    with pytest.raises(ValidationError):
        encode_turn_cursor(0)


def test_submit_request_and_title_validation() -> None:
    maximum_title = "x" * 500
    cid = uuid4()

    created = ConversationSubmitRequest(
        content="你好",
        client_message_id=cid,
        title=f"  {maximum_title}  ",
    )
    assert created.conversation_id is None
    assert created.title == maximum_title

    follow_up = ConversationSubmitRequest(
        conversation_id="123",
        content="继续",
        client_message_id=cid,
    )
    assert follow_up.conversation_id == "123"
    assert follow_up.title is None

    assert ConversationUpdate(title=f"\n{maximum_title}\t").title == maximum_title

    with pytest.raises(ValidationError):
        ConversationSubmitRequest(
            conversation_id="123",
            content="继续",
            client_message_id=cid,
            title="not allowed",
        )
    with pytest.raises(ValidationError):
        ConversationSubmitRequest(content="   ", client_message_id=cid)
    with pytest.raises(ValidationError):
        ConversationSubmitRequest(content="hi", client_message_id=cid, title="   ")
    with pytest.raises(ValidationError):
        ConversationSubmitRequest(
            content="hi",
            client_message_id=cid,
            title=f" {'x' * 501} ",
        )
    for title in ("\n\t", f" {'x' * 501} "):
        with pytest.raises(ValidationError):
            ConversationUpdate(title=title)


def test_openapi_exposes_only_frozen_public_http_contract(settings: Settings) -> None:
    from backend.app.main import create_app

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
        "/api/v1/conversations/{conversation_id}/turns/{turn_id}",
    }
    assert "post" not in paths["/api/v1/conversations/{conversation_id}/messages"]
    assert "get" in paths["/api/v1/conversations/{conversation_id}/messages"]

    components = schema["components"]["schemas"]
    bootstrap_properties = components["AuthenticatedBootstrapResponse"]["properties"]
    assert set(bootstrap_properties) == {"user", "csrf_token", "config"}
    serialized_schema = str(schema).casefold()
    assert "password_hash" not in serialized_schema
    assert "session_token" not in serialized_schema
    conversation_properties = components["ConversationResponse"]["properties"]
    assert "events_url" not in conversation_properties
    assert "active_turn_id" in conversation_properties

    submission = paths["/api/v1/conversations"]["post"]
    assert submission["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TurnSubmissionResponse"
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


def test_sse_envelope_enforces_f8_turn_first_contract() -> None:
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

    tool_envelope = AgentEventEnvelope.model_validate(sse_golden["tool_persisted"])
    assert isinstance(tool_envelope.data, MessagePersistedData)
    assert tool_envelope.data.usage is None

    completed = AgentEventEnvelope.model_validate(sse_golden["loop_completed"])
    assert isinstance(completed.data, LoopCompletedData)
    assert completed.data.final_message_id == "459"
    assert completed.data.model_calls == 2
    assert completed.data.tool_calls == 1
    assert completed.data.usage == expected_usage
    assert completed.model_dump(mode="json") == sse_golden["loop_completed"]

    failed = AgentEventEnvelope.model_validate(sse_golden["loop_failed"])
    assert isinstance(failed.data, LoopFailedData)
    assert failed.data.model_calls == 1
    assert failed.data.tool_calls == 0
    assert failed.model_dump(mode="json") == sse_golden["loop_failed"]

    trace_events = trace_golden["events"]
    assert isinstance(trace_events, list)
    for event_payload in trace_events:
        AgentEventEnvelope.model_validate(event_payload)

    stream_reset = sse_golden["stream_reset"]
    assert isinstance(stream_reset, dict)
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate({**stream_reset, "request_message_id": "456"})
    for invalid_turn_id in ("0", "", "abc", "-1"):
        with pytest.raises(ValidationError):
            AgentEventEnvelope.model_validate({**stream_reset, "turn_id": invalid_turn_id})

    bad_completed = deepcopy(sse_golden["loop_completed"])
    assert isinstance(bad_completed, dict)
    bad_completed_data = bad_completed["data"]
    assert isinstance(bad_completed_data, dict)
    bad_completed_data["model_calls"] = -1
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(bad_completed)

    bad_tool = deepcopy(sse_golden["tool_persisted"])
    assert isinstance(bad_tool, dict)
    bad_tool_data = bad_tool["data"]
    assert isinstance(bad_tool_data, dict)
    bad_tool_data["usage"] = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
    with pytest.raises(ValidationError):
        AgentEventEnvelope.model_validate(bad_tool)


def test_http_turn_first_schemas_match_golden_and_reject_legacy_fields() -> None:
    http_golden = _load_json("http-golden.json")

    detail = ConversationResponse.model_validate(http_golden["conversation_detail"])
    assert detail.active_turn_id is None
    assert detail.model_dump(mode="json") == http_golden["conversation_detail"]
    with pytest.raises(ValidationError):
        ConversationResponse.model_validate(
            {**detail.model_dump(mode="json"), "events_url": "/api/v1/conversations/123/events"}
        )

    turns = TurnListResponse.model_validate(http_golden["turn_list"])
    assert len(turns.items) == 1
    assert turns.items[0].turn_status is TurnStatus.COMPLETED
    assert turns.next_cursor is None
    assert turns.active_turn_id is None
    assert turns.model_dump(mode="json") == http_golden["turn_list"]
    with pytest.raises(ValidationError):
        TurnListResponse.model_validate(
            {
                **turns.model_dump(mode="json"),
                "has_more": False,
            }
        )
    with pytest.raises(ValidationError):
        TurnListResponse.model_validate(
            {
                **turns.model_dump(mode="json"),
                "total_usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            }
        )

    submission = TurnSubmissionResponse.model_validate(http_golden["turn_accepted"])
    assert submission.conversation.active_turn_id == submission.turn.id
    assert submission.turn.user_message.id == submission.turn.request_message_id
    assert submission.turn.final_message is None
    assert submission.model_dump(mode="json") == http_golden["turn_accepted"]

    step_messages = TurnMessagesResponse.model_validate(http_golden["turn_messages"])
    assert len(step_messages.items) == 3
    assert step_messages.model_dump(mode="json") == http_golden["turn_messages"]

    with pytest.raises(ValidationError):
        TurnStepMessageResponse(
            id="10",
            turn_id="789",
            sequence_no="2",
            role="tool",
            content="ok",
            tool_call_id=None,
            created_at=datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC),
        )

    user_msg = TurnUserMessageResponse(
        id="460",
        sequence_no="5",
        role="user",
        content="retry",
        created_at=datetime(2026, 7, 25, 12, 0, 0, tzinfo=UTC),
    )
    tool_step = TurnStepMessageResponse(
        id="461",
        turn_id="790",
        sequence_no="6",
        role="tool",
        content="{}",
        tool_call_id="call_1",
        created_at=datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC),
    )
    with pytest.raises(ValidationError):
        TurnResponse(
            id="790",
            conversation_id="123",
            turn_no="2",
            parent_turn_id="789",
            request_message_id="460",
            attempt_no=1,
            is_active=True,
            turn_status=TurnStatus.COMPLETED,
            final_message_id="461",
            provider="openai_chat_completions",
            model="scripted-test-model",
            model_calls=1,
            tool_calls=0,
            usage=None,
            error=None,
            events_url="/api/v1/conversations/123/turns/790/events",
            started_at=datetime(2026, 7, 25, 12, 0, 0, tzinfo=UTC),
            first_token_at=None,
            finished_at=datetime(2026, 7, 25, 12, 0, 2, tzinfo=UTC),
            user_message=user_msg,
            final_message=tool_step,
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
        turn_id=789,
        client_message_id=None,
        provider_state=None,
        metadata={},
        status=RecordStatus.NORMAL,
        created_at=datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC),
        updated_at=datetime(2026, 7, 25, 12, 0, 1, tzinfo=UTC),
    )
    assert TurnStepMessageResponse.from_record(record).turn_id == "789"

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
        events_url="/api/v1/conversations/123/turns/790/events",
        started_at=datetime(2026, 7, 25, 12, 0, 0, tzinfo=UTC),
        first_token_at=None,
        finished_at=datetime(2026, 7, 25, 12, 0, 2, tzinfo=UTC),
        user_message=user_msg,
        final_message=None,
    )
    assert failed_turn.error == TurnError(
        code="agent_execution_failed",
        message="Agent execution failed.",
    )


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
