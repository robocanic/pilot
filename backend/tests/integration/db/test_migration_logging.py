"""Process-level logging isolation for in-process Alembic migrations."""

from __future__ import annotations

import logging

from alembic import command
from alembic.config import Config


def test_migration_preserves_existing_application_loggers(database_url: str) -> None:
    logger = logging.getLogger("backend.app.services.task_registry")
    logger.disabled = False
    alembic_config = Config("backend/alembic.ini")
    alembic_config.set_main_option("sqlalchemy.url", database_url)

    command.upgrade(alembic_config, "head")

    assert logger.disabled is False
