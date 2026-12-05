"""Bootstrap and health endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from http import HTTPStatus
from typing import Annotated, cast

from backend.app.api.dependencies import (
    get_authenticated_session,
    get_redis,
    get_session_factory,
)
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.api.security import get_settings
from backend.app.common.errors import AppError
from backend.app.db import AsyncSessionFactory
from backend.app.schemas.auth import AuthenticatedBootstrapResponse
from backend.app.schemas.system import (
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
        response_model=AuthenticatedBootstrapResponse,
        tags=["system"],
    )
    async def get_bootstrap(
        request: Request,
    ) -> AuthenticatedBootstrapResponse:
        settings = get_settings(request)
        authenticated = await get_authenticated_session(request)
        return AuthenticatedBootstrapResponse.from_parts(
            user=authenticated.user,
            csrf_token=authenticated.csrf_token.reveal(),
            max_message_length=settings.agent.messages.max_message_length,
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
        request: Request,
        session_factory: Annotated[AsyncSessionFactory, Depends(get_session_factory)],
        redis: Annotated[Redis, Depends(get_redis)],
    ) -> HealthReadyResponse:
        if not bool(getattr(request.app.state, "ready", False)):
            raise AppError(
                code="service_not_ready",
                message="A required service is unavailable.",
                http_status=HTTPStatus.SERVICE_UNAVAILABLE,
            )

        async def _check_postgres() -> None:
            async with session_factory() as session:
                await session.execute(text("SELECT 1"))

        async def _check_redis() -> None:
            await cast(Awaitable[bool], redis.ping())

        try:
            async with asyncio.timeout(_READINESS_TIMEOUT_SECONDS):
                await asyncio.gather(_check_postgres(), _check_redis())
        except Exception as exc:
            raise AppError(
                code="service_not_ready",
                message="A required service is unavailable.",
                http_status=HTTPStatus.SERVICE_UNAVAILABLE,
            ) from exc
        return HealthReadyResponse()

    document_error_responses(
        router,
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
    return router
