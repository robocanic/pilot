"""Plan 01 settings contract tests."""

from pathlib import Path

import pytest
import yaml
from _pytest.monkeypatch import MonkeyPatch
from backend.app.common.config import (
    AppEnvironment,
    Settings,
)
from backend.app.common.provider import CompatibilityProfile, ProviderName
from pydantic import ValidationError


@pytest.mark.plan01
def test_settings_parse_a_complete_yaml_document(settings: Settings) -> None:
    assert settings.application.environment is AppEnvironment.TEST
    assert settings.auth.cookie.name == "pilot_session"
    assert str(settings.database.url).startswith("postgresql+asyncpg://")
    assert settings.llm.provider is ProviderName.OPENAI_CHAT_COMPLETIONS
    assert settings.llm.compatibility_profile is CompatibilityProfile.CUSTOM
    assert settings.events.redis_stream.ttl_seconds == 86_400
    assert not settings.agent.tools.web_fetch.enabled


@pytest.mark.plan01
def test_settings_load_yaml_file(
    tmp_path: Path,
    valid_config: dict[str, object],
) -> None:
    config_path = tmp_path / "settings.yaml"
    config_path.write_text(yaml.safe_dump(valid_config), encoding="utf-8")

    settings = Settings.load(config_file=config_path)

    assert settings.llm.model == "test-model"


@pytest.mark.plan01
@pytest.mark.parametrize(
    ("section", "field"),
    [("database", "url"), ("llm", "connection"), ("application", "environment")],
)
def test_settings_reject_missing_required_values(
    valid_config: dict[str, object],
    section: str,
    field: str,
) -> None:
    section_values = valid_config[section]
    assert isinstance(section_values, dict)
    del section_values[field]

    with pytest.raises(ValidationError):
        Settings(**valid_config)


@pytest.mark.plan01
@pytest.mark.parametrize(
    ("section", "field", "invalid_value"),
    [
        ("llm", "provider", "anthropic"),
        ("llm", "compatibility_profile", "unknown"),
    ],
)
def test_settings_reject_unknown_enums_and_invalid_limits(
    valid_config: dict[str, object],
    section: str,
    field: str,
    invalid_value: object,
) -> None:
    section_values = valid_config[section]
    assert isinstance(section_values, dict)
    section_values[field] = invalid_value

    with pytest.raises(ValidationError):
        Settings(**valid_config)


@pytest.mark.plan01
@pytest.mark.parametrize(
    ("path", "invalid_value"),
    [
        (("agent", "loop", "max_model_calls_per_loop"), 0),
        (("agent", "tools", "defaults", "max_output_bytes"), 0),
        (("events", "sse", "heartbeat_seconds"), -1),
    ],
)
def test_settings_reject_invalid_nested_limits(
    valid_config: dict[str, object],
    path: tuple[str, ...],
    invalid_value: object,
) -> None:
    current: object = valid_config
    for key in path[:-1]:
        assert isinstance(current, dict)
        current = current[key]
    assert isinstance(current, dict)
    current[path[-1]] = invalid_value

    with pytest.raises(ValidationError):
        Settings(**valid_config)


@pytest.mark.plan01
def test_settings_reject_a_synchronous_database_driver(
    valid_config: dict[str, object],
) -> None:
    database = valid_config["database"]
    assert isinstance(database, dict)
    database["url"] = "postgresql://pilot:pilot@127.0.0.1:5432/pilot_test"

    with pytest.raises(ValidationError, match="postgresql\\+asyncpg"):
        Settings(**valid_config)


@pytest.mark.parametrize(
    "web_fetch",
    [
        {"enabled": True, "allowed_hosts": []},
        {"enabled": True, "allowed_hosts": ["*.example.com"]},
        {"enabled": True, "allowed_hosts": ["https://example.com"]},
        {"enabled": True, "allowed_hosts": ["example.com/path"]},
    ],
)
def test_settings_reject_invalid_web_fetch_policy(
    valid_config: dict[str, object],
    web_fetch: dict[str, object],
) -> None:
    agent = valid_config["agent"]
    assert isinstance(agent, dict)
    tools = agent["tools"]
    assert isinstance(tools, dict)
    tools["web_fetch"] = web_fetch

    with pytest.raises(ValidationError):
        Settings(**valid_config)


def test_settings_normalize_web_fetch_allowed_hosts(
    valid_config: dict[str, object],
) -> None:
    agent = valid_config["agent"]
    assert isinstance(agent, dict)
    tools = agent["tools"]
    assert isinstance(tools, dict)
    tools["web_fetch"] = {
        "enabled": True,
        "allowed_hosts": ["EXAMPLE.COM.", "bücher.example"],
    }

    settings = Settings(**valid_config)

    assert settings.agent.tools.web_fetch.allowed_hosts == frozenset(
        {"example.com", "xn--bcher-kva.example"}
    )


def test_settings_allow_all_public_hosts_without_an_allowlist(
    valid_config: dict[str, object],
) -> None:
    agent = valid_config["agent"]
    assert isinstance(agent, dict)
    tools = agent["tools"]
    assert isinstance(tools, dict)
    tools["web_fetch"] = {
        "enabled": True,
        "allow_all_public_hosts": True,
        "allowed_hosts": [],
    }

    settings = Settings(**valid_config)

    assert settings.agent.tools.web_fetch.allow_all_public_hosts
    assert not settings.agent.tools.web_fetch.allowed_hosts


@pytest.mark.plan01
def test_settings_reject_insecure_production_authentication(
    valid_config: dict[str, object],
) -> None:
    application = valid_config["application"]
    assert isinstance(application, dict)
    application["environment"] = "production"

    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(**valid_config)


def test_settings_accept_secure_password_auth_in_production(
    valid_config: dict[str, object],
) -> None:
    application = valid_config["application"]
    assert isinstance(application, dict)
    application.update(
        environment="production",
        base_url="https://pilot.example.com",
    )
    valid_config["auth"] = {
        "secrets": {
            "session_digest_secret": "prod-session-secret-with-at-least-32-bytes",
            "csrf_derivation_secret": "prod-csrf-secret-with-at-least-32-characters",
        },
        "cookie": {"name": "__Host-pilot_session", "secure": True},
    }

    settings = Settings(**valid_config)

    assert settings.auth.cookie.name == "__Host-pilot_session"


def test_settings_reject_allow_all_web_fetch_in_production(
    valid_config: dict[str, object],
) -> None:
    application = valid_config["application"]
    assert isinstance(application, dict)
    application.update(
        environment="production",
        base_url="https://pilot.example.com",
    )
    valid_config["auth"] = {
        "secrets": {
            "session_digest_secret": "prod-session-secret-with-at-least-32-bytes",
            "csrf_derivation_secret": "prod-csrf-secret-with-at-least-32-characters",
        },
        "cookie": {"name": "__Host-pilot_session", "secure": True},
    }
    agent = valid_config["agent"]
    assert isinstance(agent, dict)
    tools = agent["tools"]
    assert isinstance(tools, dict)
    tools["web_fetch"] = {
        "enabled": True,
        "allow_all_public_hosts": True,
        "allowed_hosts": [],
    }

    with pytest.raises(
        ValidationError,
        match="forbid agent.tools.web_fetch.allow_all_public_hosts",
    ):
        Settings(**valid_config)


@pytest.mark.parametrize(
    "auth_values",
    [
        {
            "session_digest_secret": "same-secret-value-that-is-at-least-32-bytes",
            "csrf_derivation_secret": "same-secret-value-that-is-at-least-32-bytes",
        },
        {"idle_ttl_seconds": 43_200, "absolute_ttl_seconds": 3_600},
    ],
)
def test_settings_reject_invalid_auth_invariants(
    valid_config: dict[str, object],
    auth_values: dict[str, object],
) -> None:
    if "session_digest_secret" in auth_values:
        valid_config["auth"] = {
            "secrets": {
                "session_digest_secret": auth_values["session_digest_secret"],
                "csrf_derivation_secret": auth_values["csrf_derivation_secret"],
            }
        }
    else:
        valid_config["auth"] = {
            "session": {
                "idle_ttl_seconds": auth_values["idle_ttl_seconds"],
                "absolute_ttl_seconds": auth_values["absolute_ttl_seconds"],
            }
        }

    with pytest.raises(ValidationError):
        Settings(**valid_config)


@pytest.mark.plan01
def test_secret_value_is_not_exposed_in_representations(settings: Settings) -> None:
    assert "unit-test-placeholder" not in repr(settings)
    assert "unit-test-placeholder" not in repr(settings.llm)
    assert "**********" in repr(settings.llm.connection.api_key)


@pytest.mark.plan01
def test_environment_can_override_a_nested_yaml_value(
    tmp_path: Path,
    valid_config: dict[str, object],
    monkeypatch: MonkeyPatch,
) -> None:
    config_path = tmp_path / "settings.yaml"
    config_path.write_text(yaml.safe_dump(valid_config), encoding="utf-8")
    monkeypatch.setenv("PILOT_LLM__MODEL", "environment-model")
    monkeypatch.setenv("PILOT_AGENT__TOOLS__DEFAULTS__TIMEOUT_SECONDS", "17")

    settings = Settings.load(config_file=config_path)

    assert settings.llm.model == "environment-model"
    assert settings.agent.tools.defaults.timeout_seconds == 17


@pytest.mark.plan01
@pytest.mark.parametrize("legacy_section", ["tool", "web_fetch", "sse"])
def test_settings_reject_legacy_flat_sections(
    valid_config: dict[str, object],
    legacy_section: str,
) -> None:
    valid_config[legacy_section] = {}

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Settings(**valid_config)


@pytest.mark.plan01
def test_config_example_is_complete_and_valid() -> None:
    example_path = Path(__file__).parents[3] / "config.example.yaml"

    settings = Settings.load(config_file=example_path)

    assert settings.application.environment is AppEnvironment.DEVELOPMENT
    assert not settings.agent.tools.web_fetch.enabled
    assert not settings.agent.tools.web_fetch.allow_all_public_hosts


@pytest.mark.plan01
def test_config_example_contains_only_obvious_api_key_placeholder() -> None:
    example_path = Path(__file__).parents[3] / "config.example.yaml"
    document: object = yaml.safe_load(example_path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    llm = document["llm"]
    assert isinstance(llm, dict)
    connection = llm["connection"]
    assert isinstance(connection, dict)
    value = connection["api_key"]

    assert value == "replace-with-provider-api-key"
    assert isinstance(value, str)
    assert not value.startswith(("sk-", "AIza", "xai-"))


def _load_example_settings(
    tmp_path: Path,
    *,
    llm_overrides: dict[str, object] | None = None,
    agent_loop_overrides: dict[str, object] | None = None,
) -> Settings:
    example_path = Path(__file__).parents[3] / "config.example.yaml"
    document: object = yaml.safe_load(example_path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    if llm_overrides is not None:
        llm = document["llm"]
        assert isinstance(llm, dict)
        llm.update(llm_overrides)
    if agent_loop_overrides is not None:
        agent = document["agent"]
        assert isinstance(agent, dict)
        loop = agent["loop"]
        assert isinstance(loop, dict)
        loop.update(agent_loop_overrides)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return Settings.load(config_file=config_path)


def test_llm_stream_usage_defaults_to_none_and_accepts_explicit_booleans(tmp_path: Path) -> None:
    default_settings = _load_example_settings(tmp_path)
    assert default_settings.llm.stream_usage is None
    assert (
        _load_example_settings(tmp_path, llm_overrides={"stream_usage": True}).llm.stream_usage
        is True
    )
    assert (
        _load_example_settings(tmp_path, llm_overrides={"stream_usage": False}).llm.stream_usage
        is False
    )


def test_agent_loop_settings_reject_unknown_timeout_key(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        _load_example_settings(tmp_path, agent_loop_overrides={"max_loop_duration_seconds": 300})
