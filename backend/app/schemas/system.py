"""Health response schemas."""

from typing import Literal

from backend.app.schemas.common import ApiModel


class HealthLiveResponse(ApiModel):
    status: Literal["ok"] = "ok"


class HealthReadyResponse(ApiModel):
    status: Literal["ready"] = "ready"
