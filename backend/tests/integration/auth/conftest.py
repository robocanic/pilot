"""Real Redis fixtures isolated to the Pilot authentication namespace."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.common.config import AuthSecretsSettings, AuthSettings
from backend.app.db import AsyncSessionFactory, create_session_factory
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://pilot:pilot@127.0.0.1:5432/pilot_test"


@pytest.fixture(scope="session")
def auth_database_url() -> Iterator[str]:
    url = os.environ.get("PILOT_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    if "test" not in (make_url(url).database or "").lower():
        raise RuntimeError("PILOT_TEST_DATABASE_URL must name a dedicated test database")
    config = Config("backend/alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    yield url


@pytest_asyncio.fixture
async def auth_database_engine(auth_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(auth_database_url, pool_pre_ping=True)
    async with engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE TABLE messages, conversations, users RESTART IDENTITY CASCADE")
        )
    yield engine
    await engine.dispose()


@pytest.fixture
def auth_session_factory(auth_database_engine: AsyncEngine) -> AsyncSessionFactory:
    return create_session_factory(auth_database_engine)


@pytest_asyncio.fixture
async def auth_redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.ping()
    await _clear_auth_keys(client)
    yield client
    await _clear_auth_keys(client)
    await client.aclose()


@pytest.fixture
def auth_settings() -> AuthSettings:
    return AuthSettings(
        secrets=AuthSecretsSettings(
            session_digest_secret="integration-session-secret-at-least-32-bytes",
            csrf_derivation_secret="integration-csrf-secret-at-least-32-characters",
        )
    )


async def _clear_auth_keys(redis: Redis) -> None:
    keys = [key async for key in redis.scan_iter(match="pilot:auth:*")]
    if keys:
        await redis.delete(*keys)
