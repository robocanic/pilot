"""Dedicated real PostgreSQL and Redis fixtures for Plan 11."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.config import RedisSettings, Settings
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

DEFAULT_PLAN11_DATABASE_URL = (
    "postgresql+asyncpg://harness:harness@127.0.0.1:5432/cloud_harness_test"
)
DEFAULT_PLAN11_REDIS_URL = "redis://127.0.0.1:6379/14"


@pytest.fixture(scope="session")
def plan11_database_url() -> Iterator[str]:
    url = os.environ.get("PILOT_TEST_DATABASE_URL", DEFAULT_PLAN11_DATABASE_URL)
    database_name = make_url(url).database or ""
    if "test" not in database_name.lower():
        raise RuntimeError("PILOT_TEST_DATABASE_URL must name a dedicated test database")
    alembic_config = Config("backend/alembic.ini")
    alembic_config.set_main_option("sqlalchemy.url", url)
    command.upgrade(alembic_config, "head")
    yield url


@pytest.fixture
def plan11_settings(
    settings: Settings,
    plan11_database_url: str,
) -> Settings:
    return settings.model_copy(
        update={
            "database": settings.database.model_copy(
                update={"url": plan11_database_url}
            ),
            "redis": RedisSettings(
                url=os.environ.get("PLAN11_TEST_REDIS_URL", DEFAULT_PLAN11_REDIS_URL)
            ),
        }
    )


@pytest_asyncio.fixture
async def plan11_engine(plan11_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(plan11_database_url, pool_pre_ping=True)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def plan11_redis(plan11_settings: Settings) -> AsyncIterator[Redis]:
    redis = Redis.from_url(str(plan11_settings.redis.url), decode_responses=True)
    await redis.ping()
    await redis.flushdb()
    yield redis
    await redis.flushdb()
    await redis.aclose()


@pytest_asyncio.fixture(autouse=True)
async def clean_plan11_state(
    plan11_engine: AsyncEngine,
    plan11_redis: Redis,
) -> AsyncIterator[None]:
    del plan11_redis
    async with plan11_engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE TABLE messages, conversations, users RESTART IDENTITY CASCADE")
        )
    yield
