"""Bootstrap and health response schemas."""

from typing import Literal, Self

from backend.app.db import UserRecord, UserRole
from backend.app.schemas.common import ApiModel, EntityId


class CurrentUserResponse(ApiModel):
    id: EntityId
    display_name: str
    role: UserRole

    @classmethod
    def from_record(cls, record: UserRecord) -> Self:
        return cls(
            id=str(record.id),
            display_name=record.display_name,
            role=record.role,
        )


class FrontendConfigResponse(ApiModel):
    max_message_length: int


class BootstrapResponse(ApiModel):
    user: CurrentUserResponse
    config: FrontendConfigResponse


class HealthLiveResponse(ApiModel):
    status: Literal["ok"] = "ok"


class HealthReadyResponse(ApiModel):
    status: Literal["ready"] = "ready"
