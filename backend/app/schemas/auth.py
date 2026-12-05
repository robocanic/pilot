"""Strict public schemas for local account authentication."""

from __future__ import annotations

from typing import Self

from backend.app.db import UserRecord, UserRole
from backend.app.schemas.common import ApiModel, EntityId
from pydantic import Field


class RegisterRequest(ApiModel):
    email: str = Field(min_length=1, max_length=320)
    display_name: str = Field(min_length=1, max_length=202)
    password: str = Field(min_length=8, max_length=32)


class LoginRequest(ApiModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=8, max_length=32)


class AuthenticatedUserResponse(ApiModel):
    id: EntityId
    email: str
    display_name: str
    role: UserRole

    @classmethod
    def from_record(cls, record: UserRecord) -> Self:
        if record.email is None:
            raise ValueError("authenticated users must have an email")
        return cls(
            id=str(record.id),
            email=record.email,
            display_name=record.display_name,
            role=record.role,
        )


class AuthenticatedFrontendConfigResponse(ApiModel):
    max_message_length: int


class AuthenticatedBootstrapResponse(ApiModel):
    user: AuthenticatedUserResponse
    csrf_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    config: AuthenticatedFrontendConfigResponse

    @classmethod
    def from_parts(
        cls,
        *,
        user: UserRecord,
        csrf_token: str,
        max_message_length: int,
    ) -> Self:
        return cls(
            user=AuthenticatedUserResponse.from_record(user),
            csrf_token=csrf_token,
            config=AuthenticatedFrontendConfigResponse(
                max_message_length=max_message_length,
            ),
        )
