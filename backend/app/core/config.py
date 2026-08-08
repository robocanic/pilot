"""Validated, grouped Phase 1 application settings."""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Self

import yaml
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)


class AppEnvironment(StrEnum):
    """Supported Phase 1 runtime environments."""

    DEVELOPMENT = "development"
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class LLMProvider(StrEnum):
    """Provider protocols available in Phase 1."""

    OPENAI_CHAT_COMPLETIONS = "openai_chat_completions"


class LLMCompatibilityProfile(StrEnum):
    """OpenAI-compatible provider behavior profiles."""

    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"
    CUSTOM = "custom"


class LogLevel(StrEnum):
    """Supported application log levels."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogOutput(StrEnum):
    """Supported log destinations."""

    CONSOLE = "console"
    FILE = "file"


class LogColor(StrEnum):
    """ANSI colors available to console log levels."""

    BLACK = "black"
    RED = "red"
    GREEN = "green"
    YELLOW = "yellow"
    BLUE = "blue"
    MAGENTA = "magenta"
    CYAN = "cyan"
    WHITE = "white"
    BRIGHT_BLACK = "bright_black"
    BRIGHT_RED = "bright_red"
    BRIGHT_GREEN = "bright_green"
    BRIGHT_YELLOW = "bright_yellow"
    BRIGHT_BLUE = "bright_blue"
    BRIGHT_MAGENTA = "bright_magenta"
    BRIGHT_CYAN = "bright_cyan"
    BRIGHT_WHITE = "bright_white"


class _SettingsGroup(BaseModel):
    """Shared validation behavior for one YAML settings section."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ApplicationSettings(_SettingsGroup):
    """Application runtime and development identity settings."""

    environment: AppEnvironment
    debug: bool
    base_url: AnyHttpUrl
    dev_auth_enabled: bool
    dev_user_id: int | None = Field(default=None, ge=1)
    spa_dist_dir: Path

    @model_validator(mode="after")
    def validate_phase1_identity_mode(self) -> Self:
        """Reject startup modes for which Phase 1 has no safe identity provider."""
        if not self.dev_auth_enabled:
            raise ValueError("Phase 1 requires dev_auth_enabled because no production identity exists")
        if self.dev_user_id is None:
            raise ValueError("dev_user_id is required when dev_auth_enabled is true")
        if self.environment in {AppEnvironment.STAGING, AppEnvironment.PRODUCTION}:
            raise ValueError("Phase 1 cannot start outside a development or test environment")
        return self


class DatabaseSettings(_SettingsGroup):
    """PostgreSQL connection settings."""

    url: PostgresDsn

    @model_validator(mode="after")
    def require_asyncpg_driver(self) -> Self:
        """Prevent a synchronous database driver from entering an async application."""
        if not str(self.url).startswith("postgresql+asyncpg://"):
            raise ValueError("database.url must use the postgresql+asyncpg scheme")
        return self


class RedisSettings(_SettingsGroup):
    """Redis connection settings."""

    url: RedisDsn


class LoggingFileSettings(_SettingsGroup):
    """Rotating file destination settings."""

    path: Path
    max_bytes: int = Field(ge=1, le=1024 * 1024 * 1024)
    backup_count: int = Field(ge=0, le=100)


class LoggingSettings(_SettingsGroup):
    """Log formatting, coloring, level, and destination settings."""

    level: LogLevel
    format: str = Field(min_length=1)
    date_format: str = Field(min_length=1)
    outputs: frozenset[LogOutput] = Field(min_length=1)
    colors: dict[LogLevel, LogColor]
    file: LoggingFileSettings | None = None

    @model_validator(mode="after")
    def require_file_settings_for_file_output(self) -> Self:
        """Require rotation settings only when file output is enabled."""
        if LogOutput.FILE in self.outputs and self.file is None:
            raise ValueError("logging.file is required when logging.outputs contains file")
        return self


class LLMSettings(_SettingsGroup):
    """OpenAI-compatible Chat Completions settings."""

    provider: LLMProvider
    compatibility_profile: LLMCompatibilityProfile
    model: str = Field(min_length=1, max_length=200)
    base_url: AnyHttpUrl
    api_key: SecretStr = Field(min_length=1)
    request_timeout_seconds: float = Field(gt=0, le=300)
    max_retries: int = Field(ge=0, le=10)


class AgentSettings(_SettingsGroup):
    """Agent loop and context limits."""

    max_active_loops_per_user: int = Field(ge=1, le=100)
    max_model_calls_per_loop: int = Field(ge=1, le=100)
    max_tool_calls_per_loop: int = Field(ge=1, le=1000)
    max_message_length: int = Field(ge=1, le=1_000_000)
    context_message_limit: int = Field(ge=1, le=10_000)


class ToolSettings(_SettingsGroup):
    """Tool execution limits."""

    timeout_seconds: float = Field(gt=0, le=600)
    max_output_bytes: int = Field(ge=1, le=100 * 1024 * 1024)


class SSESettings(_SettingsGroup):
    """SSE heartbeat and Redis Stream retention limits."""

    heartbeat_seconds: float = Field(gt=0, le=60)
    event_ttl_seconds: int = Field(ge=60, le=7 * 24 * 60 * 60)
    stream_maxlen: int = Field(ge=100, le=1_000_000)

    @model_validator(mode="after")
    def require_ttl_longer_than_heartbeat(self) -> Self:
        """Ensure an active stream cannot expire between heartbeats."""
        if self.event_ttl_seconds <= self.heartbeat_seconds:
            raise ValueError("sse.event_ttl_seconds must be greater than sse.heartbeat_seconds")
        return self


class Settings(BaseSettings):
    """Complete Phase 1 settings loaded from a grouped YAML document."""

    model_config = SettingsConfigDict(
        extra="forbid",
        frozen=True,
        env_prefix="PILOT_",
        env_nested_delimiter="__",
    )

    application: ApplicationSettings
    database: DatabaseSettings
    redis: RedisSettings
    logging: LoggingSettings
    llm: LLMSettings
    agent: AgentSettings
    tool: ToolSettings
    sse: SSESettings

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Let deployment environment variables override YAML values."""
        del cls, settings_cls, dotenv_settings
        return env_settings, init_settings, file_secret_settings

    @classmethod
    def load(cls, *, config_file: str | Path | None = None) -> Self:
        """Load and validate YAML, using PILOT_CONFIG_FILE when no path is supplied."""
        configured_path = config_file or os.environ.get(
            "PILOT_CONFIG_FILE", "backend/config.yaml"
        )
        path = Path(configured_path)

        with path.open(encoding="utf-8") as stream:
            document: object = yaml.safe_load(stream)

        if not isinstance(document, dict) or any(not isinstance(key, str) for key in document):
            raise ValueError(f"{path} must contain a YAML mapping at its document root")

        return cls(**document)
