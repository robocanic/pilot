"""Explicit development identity initialization command."""

from __future__ import annotations

import asyncio

from backend.app.common.config import Settings
from backend.app.db import (
    UserRepository,
    create_engine,
    create_session_factory,
    session_scope,
)

_DEVELOPMENT_USER_DISPLAY_NAME = "Development User"


async def initialize_development_user(settings: Settings) -> None:
    """Idempotently create the configured development identity."""
    user_id = settings.application.dev_user_id
    if not settings.application.dev_auth_enabled or user_id is None:
        raise RuntimeError("Development user initialization requires dev authentication")

    engine = create_engine(settings.database)
    session_factory = create_session_factory(engine)
    try:
        async with session_scope(session_factory) as session:
            await UserRepository(session).ensure_dev_user(
                user_id=user_id,
                display_name=_DEVELOPMENT_USER_DISPLAY_NAME,
            )
    finally:
        await engine.dispose()


def main() -> None:
    """Load validated settings before starting the asynchronous initializer."""
    settings = Settings.load()
    asyncio.run(initialize_development_user(settings))


if __name__ == "__main__":
    main()
