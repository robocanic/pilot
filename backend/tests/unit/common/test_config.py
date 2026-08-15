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
    assert settings.auth.cookie_name == "pilot_session"
    assert str(settings.database.url).startswith("postgresql+asyncpg://")
    assert settings.llm.provider is ProviderName.OPENAI_CHAT_COMPLETIONS
    assert settings.llm.compatibility_profile is CompatibilityProfile.CUSTOM
    assert settings.sse.event_ttl_seconds == 86_400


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
    [("database", "url"), ("llm", "api_key"), ("application", "environment")],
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
        ("agent", "max_model_calls_per_loop", 0),
        ("tool", "max_output_bytes", 0),
        ("sse", "heartbeat_seconds", -1),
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
def test_settings_reject_a_synchronous_database_driver(
    valid_config: dict[str, object],
) -> None:
    database = valid_config["database"]
    assert isinstance(database, dict)
    database["url"] = "postgresql://pilot:pilot@127.0.0.1:5432/pilot_test"

    with pytest.raises(ValidationError, match="postgresql\\+asyncpg"):
        Settings(**valid_config)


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
        "session_digest_secret": "prod-session-secret-with-at-least-32-bytes",
        "csrf_derivation_secret": "prod-csrf-secret-with-at-least-32-characters",
        "cookie_name": "__Host-pilot_session",
        "cookie_secure": True,
    }

    settings = Settings(**valid_config)

    assert settings.auth.cookie_name == "__Host-pilot_session"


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
    auth = {
        "session_digest_secret": "test-session-secret-with-at-least-32-bytes",
        "csrf_derivation_secret": "test-csrf-secret-with-at-least-32-characters",
    }
    auth.update(auth_values)
    valid_config["auth"] = auth

    with pytest.raises(ValidationError):
        Settings(**valid_config)


@pytest.mark.plan01
def test_secret_value_is_not_exposed_in_representations(settings: Settings) -> None:
    assert "unit-test-placeholder" not in repr(settings)
    assert "unit-test-placeholder" not in repr(settings.llm)
    assert "**********" in repr(settings.llm.api_key)


@pytest.mark.plan01
def test_environment_can_override_a_nested_yaml_value(
    tmp_path: Path,
    valid_config: dict[str, object],
    monkeypatch: MonkeyPatch,
) -> None:
    config_path = tmp_path / "settings.yaml"
    config_path.write_text(yaml.safe_dump(valid_config), encoding="utf-8")
    monkeypatch.setenv("PILOT_LLM__MODEL", "environment-model")

    settings = Settings.load(config_file=config_path)

    assert settings.llm.model == "environment-model"


@pytest.mark.plan01
def test_config_example_is_complete_and_valid() -> None:
    example_path = Path(__file__).parents[3] / "config.example.yaml"

    settings = Settings.load(config_file=example_path)

    assert settings.application.environment is AppEnvironment.DEVELOPMENT


@pytest.mark.plan01
def test_config_example_contains_only_obvious_api_key_placeholder() -> None:
    example_path = Path(__file__).parents[3] / "config.example.yaml"
    document: object = yaml.safe_load(example_path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    llm = document["llm"]
    assert isinstance(llm, dict)
    value = llm["api_key"]

    assert value == "replace-with-provider-api-key"
    assert isinstance(value, str)
    assert not value.startswith(("sk-", "AIza", "xai-"))
