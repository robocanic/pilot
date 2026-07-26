"""Top-level API v1 router assembly."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

API_V1_PREFIX = "/api/v1"


class LiveResponse(BaseModel):
    """Process liveness response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok"] = "ok"


async def get_live_status() -> LiveResponse:
    """Confirm that the process and FastAPI application can serve requests."""
    return LiveResponse()


def build_api_router() -> APIRouter:
    """Build the stable v1 router seam consumed by later API plans."""
    router = APIRouter(prefix=API_V1_PREFIX)
    router.add_api_route(
        "/health/live",
        get_live_status,
        methods=["GET"],
        response_model=LiveResponse,
        tags=["system"],
    )
    return router


api_router = build_api_router()
