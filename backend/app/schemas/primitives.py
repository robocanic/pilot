"""Zero-dependency Pydantic schema primitives shared across HTTP and SSE boundaries."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
)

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
SequenceNumber = Annotated[
    str,
    Field(pattern=r"^[1-9][0-9]*$", max_length=19),
    AfterValidator(_validate_database_entity_id),
]


def _serialize_utc_datetime(value: datetime) -> str:
    normalized = value.astimezone(UTC)
    return normalized.isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[
    AwareDatetime,
    PlainSerializer(_serialize_utc_datetime, return_type=str),
]


class ApiModel(BaseModel):
    """Strict immutable JSON boundary model."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ResourceError(ApiModel):
    """Stable sanitized resource-level error payload."""

    code: str
    message: str
