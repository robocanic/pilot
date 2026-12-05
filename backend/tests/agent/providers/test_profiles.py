"""Compatibility profile and registry tests."""

import pytest
from backend.app.agent import CompatibilityProfile
from backend.app.agent.providers import (
    ProviderConfigurationError,
    create_provider_registry,
    get_profile_capabilities,
    list_profile_capabilities,
    resolve_stream_usage,
)


def test_all_profiles_have_explicit_conservative_capabilities() -> None:
    profiles = list_profile_capabilities()

    assert {item.profile for item in profiles} == set(CompatibilityProfile)
    assert all(item.supports_streaming for item in profiles)
    assert all(item.supports_function_tools for item in profiles)
    for item in profiles:
        assert {"messages", "model", "stream", "tools"} <= item.allowed_request_parameters

    deepseek = get_profile_capabilities(CompatibilityProfile.DEEPSEEK)
    assert deepseek.supports_reasoning_continuation
    assert deepseek.allowed_provider_state_fields == {
        "compatibility_profile",
        "reasoning_content",
    }
    assert not get_profile_capabilities(
        CompatibilityProfile.OPENAI
    ).supports_reasoning_continuation
    assert "enable_thinking" in get_profile_capabilities(
        CompatibilityProfile.QWEN
    ).unsupported_optional_parameters
    assert "strict" in get_profile_capabilities(
        CompatibilityProfile.CUSTOM
    ).unsupported_optional_parameters
    assert get_profile_capabilities(CompatibilityProfile.OPENAI).supports_stream_usage is True
    assert get_profile_capabilities(CompatibilityProfile.DEEPSEEK).supports_stream_usage is True
    assert get_profile_capabilities(CompatibilityProfile.QWEN).supports_stream_usage is True
    assert get_profile_capabilities(CompatibilityProfile.CUSTOM).supports_stream_usage is False


def test_resolve_stream_usage_respects_profile_defaults_and_overrides() -> None:
    assert resolve_stream_usage(CompatibilityProfile.OPENAI, None) is True
    assert resolve_stream_usage(CompatibilityProfile.DEEPSEEK, None) is True
    assert resolve_stream_usage(CompatibilityProfile.QWEN, None) is True
    assert resolve_stream_usage(CompatibilityProfile.CUSTOM, None) is False
    assert resolve_stream_usage(CompatibilityProfile.CUSTOM, True) is True
    assert resolve_stream_usage(CompatibilityProfile.OPENAI, False) is False


def test_resolve_stream_usage_rejects_unknown_profile() -> None:
    with pytest.raises(ProviderConfigurationError) as caught:
        resolve_stream_usage("unknown", True)  # type: ignore[arg-type]

    assert caught.value.code == "unknown_compatibility_profile"


@pytest.mark.parametrize(
    ("provider", "profile", "code"),
    [
        ("unknown", "custom", "unknown_provider"),
        (
            "openai_chat_completions",
            "unknown",
            "unknown_compatibility_profile",
        ),
    ],
)
def test_registry_uses_stable_errors_for_unknown_configuration(
    provider: str,
    profile: str,
    code: str,
) -> None:
    registry = create_provider_registry()

    with pytest.raises(ProviderConfigurationError) as caught:
        registry.resolve(provider, profile)

    assert caught.value.code == code
    assert provider not in str(caught.value)
