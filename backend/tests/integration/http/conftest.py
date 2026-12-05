"""Real PostgreSQL and Redis-ready HTTP fixtures for Plan 04."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.agent import AgentLoopLaunchRequest, BaseAgentLoopLauncher
from backend.app.api.dependencies import configure_http_api
from backend.app.auth import EmailNormalizer
from backend.app.auth.sessions import HmacTokenCodec, RedisSessionStore
from backend.app.common.config import Settings
from backend.app.db import (
    AsyncSessionFactory,
    UserRepository,
    create_session_factory,
    session_scope,
)
from backend.app.main import create_app
from backend.app.services.authentication import AuthenticationService
from backend.tests.fakes.auth import FakePasswordHasher
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://mera:mera@127.0.0.1:5432/mera_test"


class RecordingLauncher(BaseAgentLoopLauncher):
    """Test-only launcher recording committed launch requests."""

    def __init__(self, requests: list[AgentLoopLaunchRequest]) -> None:
        self.requests = requests

    def start(self, request: AgentLoopLaunchRequest) -> None:
        self.requests.append(request)


@pytest.fixture(scope="session")
def http_database_url() -> Iterator[str]:
    url = os.environ.get("MERA_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    database_name = make_url(url).database or ""
    if "test" not in database_name.lower():
        raise RuntimeError("MERA_TEST_DATABASE_URL must name a dedicated test database")
    alembic_config = Config("backend/alembic.ini")
    alembic_config.set_main_option("sqlalchemy.url", url)
    command.upgrade(alembic_config, "head")
    yield url


@pytest_asyncio.fixture
async def http_engine(http_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(http_database_url, pool_pre_ping=True)
    yield engine
    await engine.dispose()


@pytest.fixture
def http_session_factory(http_engine: AsyncEngine) -> AsyncSessionFactory:
    return create_session_factory(http_engine)


@pytest_asyncio.fixture(autouse=True)
async def clean_http_tables(http_engine: AsyncEngine) -> AsyncIterator[None]:
    async with http_engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE TABLE turns, messages, conversations, users RESTART IDENTITY CASCADE")
        )
    yield


@pytest_asyncio.fixture
async def registered_user(http_session_factory: AsyncSessionFactory) -> AsyncIterator[None]:
    async with session_scope(http_session_factory) as session:
        await UserRepository(session).create_registered_user(
            normalized_email="registered@example.com",
            display_name="Registered User",
            password_hash=SecretStr("$argon2id$test-registered-user"),
        )
    yield


@pytest.fixture
def launch_requests() -> list[AgentLoopLaunchRequest]:
    return []


@pytest.fixture
def recording_launcher(
    launch_requests: list[AgentLoopLaunchRequest],
) -> BaseAgentLoopLauncher:
    return RecordingLauncher(launch_requests)


@pytest_asyncio.fixture
async def http_redis(settings: Settings) -> AsyncIterator[Redis]:
    redis = Redis.from_url(str(settings.redis.url), decode_responses=True)
    await _clear_auth_redis(redis)
    yield redis
    await _clear_auth_redis(redis)
    await redis.aclose()


async def _clear_auth_redis(redis: Redis) -> None:
    keys = [key async for key in redis.scan_iter(match="mera:auth:*")]
    if keys:
        await redis.delete(*keys)


@pytest.fixture
def http_app(
    settings: Settings,
    http_session_factory: AsyncSessionFactory,
    http_redis: Redis,
    recording_launcher: BaseAgentLoopLauncher,
    password_hasher: FakePasswordHasher,
) -> FastAPI:
    app = create_app(settings)
    token_codec = HmacTokenCodec(settings.auth)
    authentication_service = AuthenticationService(
        http_session_factory,
        EmailNormalizer(),
        password_hasher,
        RedisSessionStore(http_redis, settings.auth, token_codec),
        token_codec,
    )
    configure_http_api(
        app,
        session_factory=http_session_factory,
        redis=http_redis,
        launcher=recording_launcher,
        authentication_service=authentication_service,
        token_codec=token_codec,
    )
    app.state.ready = True
    return app


@pytest.fixture
def password_hasher() -> FakePasswordHasher:
    return FakePasswordHasher()


@pytest_asyncio.fixture
async def http_client(http_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=http_app),
        base_url="http://testserver",
        headers={"Origin": "http://127.0.0.1:8000"},
    ) as client:
        registered = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "integration@example.com",
                "display_name": "Integration User",
                "password": "correct horse battery staple",
            },
        )
        assert registered.status_code == 201
        client.headers["X-CSRF-Token"] = registered.json()["csrf_token"]
        yield client


@pytest_asyncio.fixture
async def anonymous_http_client(
    http_app: FastAPI,
) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=http_app),
        base_url="http://testserver",
        headers={"Origin": "http://127.0.0.1:8000"},
    ) as client:
        yield client
