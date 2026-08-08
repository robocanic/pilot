"""Real PostgreSQL fixtures isolated to the dedicated Plan 03 test database."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.db import AsyncSessionFactory, create_session_factory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://harness:harness@127.0.0.1:5432/cloud_harness_test"
)


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """Upgrade only an explicitly test-named database."""
    url = os.environ.get("PILOT_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    database_name = make_url(url).database or ""
    if "test" not in database_name.lower():
        raise RuntimeError("PILOT_TEST_DATABASE_URL must name a dedicated test database")

    alembic_config = Config("backend/alembic.ini")
    alembic_config.set_main_option("sqlalchemy.url", url)
    command.upgrade(alembic_config, "head")
    yield url


@pytest_asyncio.fixture
async def database_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(database_engine: AsyncEngine) -> AsyncSessionFactory:
    return create_session_factory(database_engine)


@pytest_asyncio.fixture(autouse=True)
async def clean_business_tables(database_engine: AsyncEngine) -> AsyncIterator[None]:
    async with database_engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE TABLE messages, conversations, users RESTART IDENTITY CASCADE")
        )
    yield


@pytest_asyncio.fixture
async def db_session(session_factory: AsyncSessionFactory) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
        await session.rollback()
