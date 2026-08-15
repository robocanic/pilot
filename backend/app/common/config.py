"""Validated, grouped Phase 1 application settings."""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self

import yaml
from backend.app.common.provider import CompatibilityProfile, ProviderName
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
    """Application runtime settings."""

    environment: AppEnvironment
    debug: bool
    base_url: AnyHttpUrl
    spa_dist_dir: Path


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


class AuthSettings(_SettingsGroup):
    """Local account authentication and browser-session security settings."""

    session_digest_secret: SecretStr = Field(
        default=SecretStr("local-only-session-secret-replace-me"),
        min_length=32,
    )
    csrf_derivation_secret: SecretStr = Field(
        default=SecretStr("local-only-csrf-secret-replace-this"),
        min_length=32,
    )
    session_namespace: str = Field(
        default="pilot:auth:session:v1:",
        pattern=r"^[a-z0-9][a-z0-9:_-]*:$",
    )
    cookie_name: str = Field(default="pilot_session", min_length=1, max_length=128)
    cookie_secure: bool = False
    idle_ttl_seconds: int = Field(default=43_200, ge=60, le=31 * 24 * 60 * 60)
    absolute_ttl_seconds: int = Field(default=604_800, ge=60, le=90 * 24 * 60 * 60)
    last_seen_write_interval_seconds: int = Field(default=300, ge=1, le=3_600)
    redis_operation_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    argon2_memory_cost_kib: int = Field(default=19_456, ge=19_456, le=1_048_576)
    argon2_time_cost: int = Field(default=2, ge=2, le=20)
    argon2_parallelism: int = Field(default=1, ge=1, le=16)
    argon2_hash_length: int = Field(default=32, ge=16, le=128)
    argon2_salt_length: int = Field(default=16, ge=16, le=64)
    hash_workers: int = Field(default=2, ge=1, le=8)
    hash_queue_size: int = Field(default=8, ge=0, le=64)
    hash_queue_timeout_seconds: float = Field(default=0.25, ge=0.05, le=5)
    hash_operation_timeout_seconds: float = Field(default=10, ge=1, le=30)

    @model_validator(mode="after")
    def validate_auth_invariants(self) -> Self:
        """Keep secrets, expiry, and Cookie scope unambiguous."""
        secrets = {
            self.session_digest_secret.get_secret_value(),
            self.csrf_derivation_secret.get_secret_value(),
        }
        if len(secrets) != 2:
            raise ValueError("authentication secrets must be distinct")
        if self.absolute_ttl_seconds < self.idle_ttl_seconds:
            raise ValueError("auth absolute TTL must not be shorter than idle TTL")
        if self.last_seen_write_interval_seconds > self.idle_ttl_seconds:
            raise ValueError("auth last-seen interval must not exceed idle TTL")
        if self.cookie_name.startswith("__Host-") and not self.cookie_secure:
            raise ValueError("__Host- authentication cookies must be Secure")
        return self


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

    provider: Literal[ProviderName.OPENAI_CHAT_COMPLETIONS]
    compatibility_profile: CompatibilityProfile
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
    auth: AuthSettings = Field(default_factory=AuthSettings)
    logging: LoggingSettings
    llm: LLMSettings
    agent: AgentSettings
    tool: ToolSettings
    sse: SSESettings

    @model_validator(mode="after")
    def validate_auth_environment(self) -> Self:
        """Reject unsafe authentication settings in production-like environments."""
        production_like = self.application.environment in {
            AppEnvironment.STAGING,
            AppEnvironment.PRODUCTION,
        }
        if production_like:
            if str(self.application.base_url).split(":", maxsplit=1)[0] != "https":
                raise ValueError("staging and production authentication require an HTTPS base URL")
            if not self.auth.cookie_secure or self.auth.cookie_name != "__Host-pilot_session":
                raise ValueError(
                    "staging and production require the Secure __Host-pilot_session cookie"
                )
            for secret in (
                self.auth.session_digest_secret,
                self.auth.csrf_derivation_secret,
            ):
                lowered = secret.get_secret_value().casefold()
                if any(marker in lowered for marker in ("replace", "example", "development")):
                    raise ValueError("staging and production require non-example auth secrets")
        return self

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
        configured_path = config_file or os.environ.get("PILOT_CONFIG_FILE", "backend/config.yaml")
        path = Path(configured_path)

        with path.open(encoding="utf-8") as stream:
            document: object = yaml.safe_load(stream)

        if not isinstance(document, dict) or any(not isinstance(key, str) for key in document):
            raise ValueError(f"{path} must contain a YAML mapping at its document root")

        return cls(**document)
