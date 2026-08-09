"""Bootstrap and health endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from http import HTTPStatus
from typing import Annotated, cast

from backend.app.api.dependencies import (
    get_current_user,
    get_redis,
    get_session_factory,
)
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.common.config import Settings
from backend.app.common.errors import AppError
from backend.app.db import AsyncSessionFactory, UserRecord
from backend.app.schemas.system import (
    BootstrapResponse,
    CurrentUserResponse,
    FrontendConfigResponse,
    HealthLiveResponse,
    HealthReadyResponse,
)
from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis
from sqlalchemy import text

_READINESS_TIMEOUT_SECONDS = 5.0


def build_system_router() -> APIRouter:
    router = APIRouter(route_class=ErrorEnvelopeRoute)

    @router.get(
        "/bootstrap",
        response_model=BootstrapResponse,
        tags=["system"],
    )
    async def get_bootstrap(
        request: Request,
        user: Annotated[UserRecord, Depends(get_current_user)],
    ) -> BootstrapResponse:
        settings = cast(Settings, request.app.state.settings)
        return BootstrapResponse(
            user=CurrentUserResponse.from_record(user),
            config=FrontendConfigResponse(
                max_message_length=settings.agent.max_message_length,
            ),
        )

    @router.get(
        "/health/live",
        response_model=HealthLiveResponse,
        tags=["system"],
    )
    async def get_live() -> HealthLiveResponse:
        return HealthLiveResponse()

    @router.get(
        "/health/ready",
        response_model=HealthReadyResponse,
        tags=["system"],
    )
    async def get_ready(
        session_factory: Annotated[AsyncSessionFactory, Depends(get_session_factory)],
        redis: Annotated[Redis, Depends(get_redis)],
    ) -> HealthReadyResponse:
        try:
            async with asyncio.timeout(_READINESS_TIMEOUT_SECONDS):
                async with session_factory() as session:
                    await session.execute(text("SELECT 1"))
                await cast(Awaitable[bool], redis.ping())
        except Exception as exc:
            raise AppError(
                code="service_not_ready",
                message="A required service is unavailable.",
                http_status=HTTPStatus.SERVICE_UNAVAILABLE,
            ) from exc
        return HealthReadyResponse()

    document_error_responses(
        router,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
    return router
