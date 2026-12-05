"""Validated, grouped Phase 1 application settings."""

from __future__ import annotations

import os
import re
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
    field_validator,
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


class ApplicationWebSettings(_SettingsGroup):
    """SPA distribution settings owned by the web application."""

    spa_dist_dir: Path


class ApplicationSettings(_SettingsGroup):
    """Application runtime settings."""

    environment: AppEnvironment
    debug: bool
    base_url: AnyHttpUrl
    web: ApplicationWebSettings


class DatabaseSettings(_SettingsGroup):
    """PostgreSQL connection, pool, and timeout settings."""

    url: PostgresDsn
    pool_size: int = Field(default=10, ge=1, le=200)
    max_overflow: int = Field(default=20, ge=0, le=200)
    pool_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    pool_recycle_seconds: int = Field(default=1_800, ge=60, le=86_400)
    connect_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    command_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    statement_timeout_ms: int = Field(default=30_000, ge=1_000, le=300_000)
    lock_timeout_ms: int = Field(default=10_000, ge=500, le=120_000)

    @model_validator(mode="after")
    def require_asyncpg_driver(self) -> Self:
        """Prevent a synchronous database driver from entering an async application."""
        if not str(self.url).startswith("postgresql+asyncpg://"):
            raise ValueError("database.url must use the postgresql+asyncpg scheme")
        return self


class RedisSettings(_SettingsGroup):
    """Redis connection, pool, and timeout settings."""

    url: RedisDsn
    max_connections: int = Field(default=64, ge=4, le=1_024)
    sse_max_connections: int = Field(default=128, ge=4, le=4_096)
    socket_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    socket_timeout_seconds: float = Field(default=10.0, gt=0, le=120)


class AuthSecretsSettings(_SettingsGroup):
    """Secrets used to digest sessions and derive CSRF tokens."""

    session_digest_secret: SecretStr = Field(
        default=SecretStr("local-only-session-secret-replace-me"),
        min_length=32,
    )
    csrf_derivation_secret: SecretStr = Field(
        default=SecretStr("local-only-csrf-secret-replace-this"),
        min_length=32,
    )

    @model_validator(mode="after")
    def require_distinct_secrets(self) -> Self:
        if (
            self.session_digest_secret.get_secret_value()
            == self.csrf_derivation_secret.get_secret_value()
        ):
            raise ValueError("authentication secrets must be distinct")
        return self


class AuthCookieSettings(_SettingsGroup):
    """Browser Session Cookie settings."""

    name: str = Field(
        default="mera_session",
        min_length=1,
        max_length=128,
        pattern=r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$",
    )
    secure: bool = False

    @model_validator(mode="after")
    def require_secure_host_cookie(self) -> Self:
        if self.name.startswith("__Host-") and not self.secure:
            raise ValueError("__Host- authentication cookies must be Secure")
        return self


class AuthSessionSettings(_SettingsGroup):
    """Redis-backed browser Session lifecycle settings."""

    namespace: str = Field(
        default="mera:auth:session:v1:",
        pattern=r"^[a-z0-9][a-z0-9:_-]*:$",
    )
    idle_ttl_seconds: int = Field(default=43_200, ge=60, le=31 * 24 * 60 * 60)
    absolute_ttl_seconds: int = Field(default=604_800, ge=60, le=90 * 24 * 60 * 60)
    last_seen_write_interval_seconds: int = Field(default=300, ge=1, le=3_600)
    redis_operation_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    @model_validator(mode="after")
    def validate_expiry_invariants(self) -> Self:
        if self.absolute_ttl_seconds < self.idle_ttl_seconds:
            raise ValueError("auth absolute TTL must not be shorter than idle TTL")
        if self.last_seen_write_interval_seconds > self.idle_ttl_seconds:
            raise ValueError("auth last-seen interval must not exceed idle TTL")
        return self


class AuthArgon2Settings(_SettingsGroup):
    """Argon2id cost and output settings."""

    memory_cost_kib: int = Field(default=19_456, ge=19_456, le=1_048_576)
    time_cost: int = Field(default=2, ge=2, le=20)
    parallelism: int = Field(default=1, ge=1, le=16)
    hash_length: int = Field(default=32, ge=16, le=128)
    salt_length: int = Field(default=16, ge=16, le=64)


class AuthPasswordExecutorSettings(_SettingsGroup):
    """Bounded password hashing executor settings."""

    workers: int = Field(default=2, ge=1, le=8)
    queue_size: int = Field(default=8, ge=0, le=64)
    queue_timeout_seconds: float = Field(default=0.25, ge=0.05, le=5)
    operation_timeout_seconds: float = Field(default=10, ge=1, le=30)


class AuthPasswordSettings(_SettingsGroup):
    """Password hashing algorithm and executor settings."""

    argon2: AuthArgon2Settings = Field(default_factory=AuthArgon2Settings)
    executor: AuthPasswordExecutorSettings = Field(
        default_factory=AuthPasswordExecutorSettings
    )


class AuthSettings(_SettingsGroup):
    """Local account authentication and browser-session security settings."""

    secrets: AuthSecretsSettings = Field(default_factory=AuthSecretsSettings)
    cookie: AuthCookieSettings = Field(default_factory=AuthCookieSettings)
    session: AuthSessionSettings = Field(default_factory=AuthSessionSettings)
    password: AuthPasswordSettings = Field(default_factory=AuthPasswordSettings)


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


class LLMConnectionSettings(_SettingsGroup):
    """Provider endpoint, credential, timeout, and retry settings."""

    base_url: AnyHttpUrl
    api_key: SecretStr = Field(min_length=1)
    request_timeout_seconds: float = Field(gt=0, le=300)
    max_retries: int = Field(ge=0, le=10)


class LLMSettings(_SettingsGroup):
    """OpenAI-compatible Chat Completions model settings."""

    provider: Literal[ProviderName.OPENAI_CHAT_COMPLETIONS]
    compatibility_profile: CompatibilityProfile
    model: str = Field(min_length=1, max_length=200)
    connection: LLMConnectionSettings
    stream_usage: bool | None = None


class AgentLoopSettings(_SettingsGroup):
    """Agent loop concurrency, call limits, and multi-worker lease settings."""

    max_active_loops_per_user: int = Field(ge=1, le=100)
    max_model_calls_per_loop: int = Field(ge=1, le=100)
    max_tool_calls_per_loop: int = Field(ge=1, le=1000)
    lease_ttl_seconds: float = Field(default=60.0, gt=0, le=600)
    lease_heartbeat_interval_seconds: float = Field(default=20.0, gt=0, le=300)
    lease_recovery_interval_seconds: float = Field(default=30.0, gt=0, le=600)

    @model_validator(mode="after")
    def validate_lease_timings(self) -> Self:
        if self.lease_ttl_seconds <= self.lease_heartbeat_interval_seconds:
            raise ValueError(
                "agent.loop.lease_ttl_seconds must be greater than "
                "agent.loop.lease_heartbeat_interval_seconds"
            )
        return self


class AgentMessageSettings(_SettingsGroup):
    """User input and model context limits."""

    max_message_length: int = Field(ge=1, le=1_000_000)
    context_message_limit: int = Field(ge=1, le=10_000)


class ToolDefaultsSettings(_SettingsGroup):
    """Default execution limits shared by registered tools."""

    timeout_seconds: float = Field(gt=0, le=600)
    max_output_bytes: int = Field(ge=1, le=100 * 1024 * 1024)


_WEB_FETCH_DOMAIN = re.compile(
    r"^(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z"
)


def normalize_hostname(raw_host: str) -> str:
    """Normalize a hostname to canonical lowercase ASCII IDNA without trailing dot."""
    host = raw_host.strip().rstrip(".").casefold()
    return host.encode("idna").decode("ascii")


class WebFetchSettings(_SettingsGroup):
    """Outbound HTTP GET Tool settings."""

    enabled: bool = False
    allow_all_public_hosts: bool = False
    allowed_hosts: frozenset[str] = Field(default_factory=frozenset, max_length=100)
    request_timeout_seconds: float = Field(default=10, gt=0, le=60)
    max_response_bytes: int = Field(default=262_144, ge=1, le=10 * 1024 * 1024)

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def normalize_allowed_hosts(cls, value: object) -> object:
        if not isinstance(value, (list, tuple, set, frozenset)):
            return value
        normalized: set[str] = set()
        for item in value:
            if not isinstance(item, str):
                raise ValueError("web_fetch allowed hosts must be strings")
            try:
                ascii_host = normalize_hostname(item)
            except UnicodeError as exc:
                raise ValueError("web_fetch allowed host is invalid") from exc
            if not _WEB_FETCH_DOMAIN.fullmatch(ascii_host):
                raise ValueError("web_fetch allowed host is invalid")
            normalized.add(ascii_host)
        return frozenset(normalized)

    @model_validator(mode="after")
    def require_hosts_when_enabled(self) -> Self:
        if self.enabled and not self.allow_all_public_hosts and not self.allowed_hosts:
            raise ValueError(
                "web_fetch requires allowed_hosts unless allow_all_public_hosts is enabled"
            )
        return self


class AgentToolSettings(_SettingsGroup):
    """Tool executor defaults and concrete Tool settings."""

    defaults: ToolDefaultsSettings
    web_fetch: WebFetchSettings = Field(default_factory=WebFetchSettings)


class AgentSettings(_SettingsGroup):
    """Agent loop, message, and Tool settings."""

    loop: AgentLoopSettings
    messages: AgentMessageSettings
    tools: AgentToolSettings


class EventSSESettings(_SettingsGroup):
    """SSE transport heartbeat settings."""

    heartbeat_seconds: float = Field(gt=0, le=60)


class EventRedisStreamSettings(_SettingsGroup):
    """Redis Stream retention settings for Agent events."""

    ttl_seconds: int = Field(ge=60, le=7 * 24 * 60 * 60)
    maxlen: int = Field(ge=100, le=1_000_000)


class EventSettings(_SettingsGroup):
    """Agent event transport and retention settings."""

    sse: EventSSESettings
    redis_stream: EventRedisStreamSettings

    @model_validator(mode="after")
    def require_ttl_longer_than_heartbeat(self) -> Self:
        """Ensure an active stream cannot expire between heartbeats."""
        if self.redis_stream.ttl_seconds <= self.sse.heartbeat_seconds:
            raise ValueError(
                "events.redis_stream.ttl_seconds must be greater than "
                "events.sse.heartbeat_seconds"
            )
        return self


class Settings(BaseSettings):
    """Complete Phase 1 settings loaded from a grouped YAML document."""

    model_config = SettingsConfigDict(
        extra="forbid",
        frozen=True,
        env_prefix="MERA_",
        env_nested_delimiter="__",
    )

    application: ApplicationSettings
    database: DatabaseSettings
    redis: RedisSettings
    auth: AuthSettings = Field(default_factory=AuthSettings)
    logging: LoggingSettings
    llm: LLMSettings
    agent: AgentSettings
    events: EventSettings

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
            if not self.auth.cookie.secure or self.auth.cookie.name != "__Host-mera_session":
                raise ValueError(
                    "staging and production require the Secure __Host-mera_session cookie"
                )
            for secret in (
                self.auth.secrets.session_digest_secret,
                self.auth.secrets.csrf_derivation_secret,
            ):
                lowered = secret.get_secret_value().casefold()
                if any(marker in lowered for marker in ("replace", "example", "development")):
                    raise ValueError("staging and production require non-example auth secrets")
            web_fetch = self.agent.tools.web_fetch
            if web_fetch.enabled and web_fetch.allow_all_public_hosts:
                raise ValueError(
                    "staging and production forbid "
                    "agent.tools.web_fetch.allow_all_public_hosts"
                )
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
        """Load and validate YAML, using MERA_CONFIG_FILE when no path is supplied."""
        configured_path = config_file or os.environ.get("MERA_CONFIG_FILE", "backend/config.yaml")
        path = Path(configured_path)

        with path.open(encoding="utf-8") as stream:
            document: object = yaml.safe_load(stream)

        if not isinstance(document, dict) or any(not isinstance(key, str) for key in document):
            raise ValueError(f"{path} must contain a YAML mapping at its document root")

        return cls(**document)
