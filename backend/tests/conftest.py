"""Shared test fixtures for backend plans."""

from copy import deepcopy

import pytest
from backend.app.common.config import Settings

VALID_CONFIG: dict[str, object] = {
    "application": {
        "environment": "test",
        "debug": False,
        "base_url": "http://127.0.0.1:8000",
        "web": {"spa_dist_dir": "backend/app/web/static"},
    },
    "database": {
        "url": "postgresql+asyncpg://pilot:pilot@127.0.0.1:5432/pilot_test"
    },
    "redis": {"url": "redis://127.0.0.1:6379/15"},
    "logging": {
        "level": "INFO",
        "format": "%(levelname)s %(message)s",
        "date_format": "%Y-%m-%d %H:%M:%S",
        "outputs": ["console"],
        "colors": {
            "DEBUG": "bright_black",
            "INFO": "green",
            "WARNING": "yellow",
            "ERROR": "red",
            "CRITICAL": "bright_red",
        },
        "file": {
            "path": "logs/test.log",
            "max_bytes": 1048576,
            "backup_count": 1,
        },
    },
    "llm": {
        "provider": "openai_chat_completions",
        "compatibility_profile": "custom",
        "model": "test-model",
        "connection": {
            "base_url": "https://example.invalid/v1",
            "api_key": "unit-test-placeholder",
            "request_timeout_seconds": 60,
            "max_retries": 2,
        },
    },
    "agent": {
        "loop": {
            "max_active_loops_per_user": 4,
            "max_model_calls_per_loop": 12,
            "max_tool_calls_per_loop": 24,
        },
        "messages": {
            "max_message_length": 32768,
            "context_message_limit": 200,
        },
        "tools": {
            "defaults": {
                "timeout_seconds": 60,
                "max_output_bytes": 1048576,
            },
        },
    },
    "events": {
        "sse": {"heartbeat_seconds": 15},
        "redis_stream": {"ttl_seconds": 86400, "maxlen": 10000},
    },
}


@pytest.fixture
def valid_config() -> dict[str, object]:
    """Return an isolated complete settings document."""
    return deepcopy(VALID_CONFIG)


@pytest.fixture
def settings(valid_config: dict[str, object]) -> Settings:
    """Build settings from explicit typed input without reading a developer configuration."""
    return Settings(**valid_config)
