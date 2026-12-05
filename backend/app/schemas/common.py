"""Shared HTTP schema primitives and opaque pagination cursors."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from datetime import UTC, datetime
from typing import Annotated

from backend.app.db import ConversationCursor
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationError,
)

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
DEFAULT_TURN_PAGE_SIZE = 20
MAX_TURN_PAGE_SIZE = 50
DEFAULT_CONVERSATION_TITLE = "新对话"
MAX_CONVERSATION_TITLE_LENGTH = 500
AUTO_CONVERSATION_TITLE_LENGTH = 80

MAX_DATABASE_ENTITY_ID = 9_223_372_036_854_775_807


def _validate_database_entity_id(value: str) -> str:
    if int(value) > MAX_DATABASE_ENTITY_ID:
        raise ValueError("entity ID exceeds PostgreSQL BIGINT")
    return value


EntityId = Annotated[
    str,
    Field(pattern=r"^[1-9][0-9]*$", max_length=19),
    AfterValidator(_validate_database_entity_id),
]
SequenceNumber = Annotated[str, Field(pattern=r"^[1-9][0-9]*$")]


def _serialize_utc_datetime(value: datetime) -> str:
    normalized = value.astimezone(UTC)
    return normalized.isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[datetime, PlainSerializer(_serialize_utc_datetime, return_type=str)]


class ApiModel(BaseModel):
    """Strict immutable JSON boundary model."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CursorPageQuery(ApiModel):
    """Shared cursor pagination query parameters (`cursor` + `limit`)."""

    cursor: str | None = Field(default=None, max_length=1024)
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)


class TurnPageQuery(CursorPageQuery):
    """Turn-list cursor pagination query parameters."""

    limit: int = Field(default=DEFAULT_TURN_PAGE_SIZE, ge=1, le=MAX_TURN_PAGE_SIZE)


class CursorPageResponse[ItemT](ApiModel):
    """Shared cursor-paginated response envelope (`items` + `next_cursor`)."""

    items: tuple[ItemT, ...]
    next_cursor: str | None


class InvalidCursorError(ValueError):
    """An opaque cursor is malformed, altered, or uses an unsupported version."""


class _ConversationCursorPayload(ApiModel):
    version: int = Field(default=1, ge=1, le=1)
    kind: str = Field(default="conversation", pattern=r"^conversation$")
    updated_at: AwareDatetime
    id: int = Field(gt=0, le=MAX_DATABASE_ENTITY_ID)


class _TurnCursorPayload(ApiModel):
    version: int = Field(default=1, ge=1, le=1)
    kind: str = Field(default="turn", pattern=r"^turn$")
    before_turn_no: int = Field(gt=0, le=MAX_DATABASE_ENTITY_ID)


def encode_conversation_cursor(cursor: ConversationCursor) -> str:
    """Encode a stable database cursor as a versioned opaque token."""
    payload = _ConversationCursorPayload(
        updated_at=cursor.updated_at,
        id=cursor.id,
    )
    return _encode_payload(payload.model_dump_json().encode())


def decode_conversation_cursor(token: str) -> ConversationCursor:
    """Validate and decode a Conversation list cursor."""
    try:
        payload = _ConversationCursorPayload.model_validate_json(_decode_payload(token))
    except (UnicodeDecodeError, ValidationError, ValueError) as exc:
        raise InvalidCursorError("invalid conversation cursor") from exc
    return ConversationCursor(updated_at=payload.updated_at, id=payload.id)


def encode_turn_cursor(before_turn_no: int) -> str:
    """Encode the earliest returned Turn number for reverse turn pagination."""
    payload = _TurnCursorPayload(before_turn_no=before_turn_no)
    return _encode_payload(payload.model_dump_json().encode())


def decode_turn_cursor(token: str) -> int:
    """Validate and decode a Turn list cursor."""
    try:
        payload = _TurnCursorPayload.model_validate_json(_decode_payload(token))
    except (UnicodeDecodeError, ValidationError, ValueError) as exc:
        raise InvalidCursorError("invalid turn cursor") from exc
    return payload.before_turn_no


def _encode_payload(payload: bytes) -> str:
    checksum = hashlib.sha256(payload).digest()
    return f"{_urlsafe_encode(payload)}.{_urlsafe_encode(checksum)}"


def _decode_payload(token: str) -> bytes:
    if not token or len(token) > 1024:
        raise InvalidCursorError("cursor length is invalid")
    parts = token.split(".")
    if len(parts) != 2:
        raise InvalidCursorError("cursor structure is invalid")
    try:
        payload = _urlsafe_decode(parts[0])
        checksum = _urlsafe_decode(parts[1])
    except (binascii.Error, ValueError) as exc:
        raise InvalidCursorError("cursor encoding is invalid") from exc
    if len(checksum) != hashlib.sha256().digest_size:
        raise InvalidCursorError("cursor checksum length is invalid")
    expected = hashlib.sha256(payload).digest()
    if not hmac.compare_digest(checksum, expected):
        raise InvalidCursorError("cursor checksum is invalid")
    return payload


def _urlsafe_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _urlsafe_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.b64decode(
        value + padding,
        altchars=b"-_",
        validate=True,
    )
