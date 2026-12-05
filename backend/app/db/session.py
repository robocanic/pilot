"""Async SQLAlchemy engine and session lifecycle helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from backend.app.common.config import DatabaseSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

AsyncSessionFactory = async_sessionmaker[AsyncSession]


def create_engine(settings: DatabaseSettings, *, echo: bool = False) -> AsyncEngine:
    """Create a lazy async engine with bounded pool sizing and PostgreSQL timeouts."""
    return create_async_engine(
        str(settings.url),
        echo=echo,
        pool_pre_ping=True,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout_seconds,
        pool_recycle=settings.pool_recycle_seconds,
        connect_args={
            "timeout": settings.connect_timeout_seconds,
            "command_timeout": settings.command_timeout_seconds,
            "server_settings": {
                "lock_timeout": f"{settings.lock_timeout_ms}ms",
                "statement_timeout": f"{settings.statement_timeout_ms}ms",
            },
        },
    )


def create_session_factory(engine: AsyncEngine) -> AsyncSessionFactory:
    """Build sessions that keep loaded values available after commit."""
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope(factory: AsyncSessionFactory) -> AsyncIterator[AsyncSession]:
    """Provide one read-write transaction-scoped session to one async task."""
    async with factory() as session:
        async with session.begin():
            yield session


@asynccontextmanager
async def read_only_scope(
    factory: AsyncSessionFactory,
    *,
    repeatable_read: bool = False,
) -> AsyncIterator[AsyncSession]:
    """Provide a read-only transaction, optionally with a consistent REPEATABLE READ snapshot."""
    async with factory() as session:
        async with session.begin():
            if repeatable_read:
                await session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
            else:
                await session.execute(text("SET TRANSACTION READ ONLY"))
            yield session
