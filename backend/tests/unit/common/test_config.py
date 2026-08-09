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
    assert settings.application.dev_user_id == 1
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
def test_settings_reject_unsupported_production_identity_mode(
    valid_config: dict[str, object],
) -> None:
    application = valid_config["application"]
    assert isinstance(application, dict)
    application["environment"] = "production"

    with pytest.raises(ValidationError, match="cannot start"):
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
