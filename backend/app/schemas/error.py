"""Stable public HTTP error envelope."""

from backend.app.schemas.common import ApiModel


class PublicError(ApiModel):
    code: str
    message: str
    request_id: str


class ErrorEnvelope(ApiModel):
    error: PublicError
