"""Bootstrap, liveness, readiness, and identity boundary integration."""

import pytest
from backend.app.db import (
    AsyncSessionFactory,
    RecordStatus,
    User,
    create_session_factory,
)
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.asyncio


async def test_api_v1_not_found_and_method_errors_use_public_envelope(
    http_client: AsyncClient,
) -> None:
    not_found = await http_client.get(
        "/api/v1/does-not-exist",
        headers={"X-Request-ID": "req_missing"},
    )
    wrong_method = await http_client.put(
        "/api/v1/conversations",
        headers={"X-Request-ID": "req_method"},
    )

    assert not_found.status_code == 404
    assert not_found.headers["X-Request-ID"] == "req_missing"
    assert not_found.json() == {
        "error": {
            "code": "route_not_found",
            "message": "API route not found.",
            "request_id": "req_missing",
        }
    }
    assert wrong_method.status_code == 405
    assert wrong_method.headers["X-Request-ID"] == "req_method"
    assert wrong_method.json()["error"] == {
        "code": "method_not_allowed",
        "message": "The request method is not allowed for this resource.",
        "request_id": "req_method",
    }


async def test_bootstrap_live_and_ready_are_safe(
    http_client: AsyncClient,
) -> None:
    bootstrap = await http_client.get("/api/v1/bootstrap")
    live = await http_client.get("/api/v1/health/live")
    ready = await http_client.get("/api/v1/health/ready")

    assert bootstrap.status_code == 200
    assert bootstrap.json() == {
        "user": {
            "id": "1",
            "email": "integration@example.com",
            "display_name": "Integration User",
            "role": "user",
        },
        "csrf_token": bootstrap.json()["csrf_token"],
        "config": {
            "max_message_length": 32768,
        },
    }
    serialized = bootstrap.text.lower()
    assert "api_key" not in serialized
    assert "database" not in serialized
    assert "redis" not in serialized
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}


async def test_deleted_authenticated_identity_fails_closed(
    http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
) -> None:
    async with http_session_factory.begin() as session:
        await session.execute(update(User).where(User.id == 1).values(status=RecordStatus.DELETED))

    response = await http_client.get(
        "/api/v1/bootstrap",
        headers={"X-Request-ID": "req_identity_test"},
    )

    assert response.status_code == 401
    assert response.headers["X-Request-ID"] == "req_identity_test"
    assert response.json() == {
        "error": {
            "code": "auth_required",
            "message": "Authentication is required.",
            "request_id": "req_identity_test",
        }
    }


@pytest.mark.parametrize("failed_dependency", ["postgres", "redis"])
async def test_ready_dependency_failure_is_redacted(
    failed_dependency: str,
    http_app: FastAPI,
    http_client: AsyncClient,
) -> None:
    bad_redis: Redis | None = None
    bad_engine: AsyncEngine | None = None
    if failed_dependency == "postgres":
        bad_engine = create_async_engine(
            "postgresql+asyncpg://pilot:private-password@127.0.0.1:1/unavailable"
        )
        http_app.state.session_factory = create_session_factory(bad_engine)
    else:
        bad_redis = Redis.from_url(
            "redis://:private-password@127.0.0.1:1/0",
            decode_responses=True,
            socket_connect_timeout=0.1,
            socket_timeout=0.1,
        )
        http_app.state.redis = bad_redis

    try:
        response = await http_client.get(
            "/api/v1/health/ready",
            headers={"X-Request-ID": f"req_ready_{failed_dependency}"},
        )
    finally:
        if bad_redis is not None:
            await bad_redis.aclose()
        if bad_engine is not None:
            await bad_engine.dispose()

    assert response.status_code == 503
    assert response.headers["X-Request-ID"] == f"req_ready_{failed_dependency}"
    assert response.json() == {
        "error": {
            "code": "service_not_ready",
            "message": "A required service is unavailable.",
            "request_id": f"req_ready_{failed_dependency}",
        }
    }
    assert "private-password" not in response.text
    assert "127.0.0.1" not in response.text
