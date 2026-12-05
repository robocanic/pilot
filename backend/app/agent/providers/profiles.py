"""Explicit compatibility profiles for the Phase 1 provider."""

from types import MappingProxyType

from backend.app.agent.providers.base import ProviderConfigurationError
from backend.app.common.provider import CompatibilityProfile
from backend.app.schemas.provider import ProviderProfileCapabilities

_COMMON_REQUEST_PARAMETERS = frozenset(
    {
        "messages",
        "model",
        "stream",
        "tool_choice",
        "tools",
    }
)

_PROFILE_CAPABILITIES = MappingProxyType(
    {
        CompatibilityProfile.OPENAI: ProviderProfileCapabilities(
            profile=CompatibilityProfile.OPENAI,
            supports_streaming=True,
            supports_function_tools=True,
            supports_reasoning_continuation=False,
            supports_stream_usage=True,
            allowed_request_parameters=(
                _COMMON_REQUEST_PARAMETERS | {"stream_options"}
            ),
            allowed_provider_state_fields=frozenset(),
            unsupported_optional_parameters=frozenset(
                {"reasoning_content", "provider_specific_extra_body"}
            ),
        ),
        CompatibilityProfile.DEEPSEEK: ProviderProfileCapabilities(
            profile=CompatibilityProfile.DEEPSEEK,
            supports_streaming=True,
            supports_function_tools=True,
            supports_reasoning_continuation=True,
            supports_stream_usage=True,
            allowed_request_parameters=(
                _COMMON_REQUEST_PARAMETERS | {"reasoning_content", "stream_options"}
            ),
            allowed_provider_state_fields=frozenset(
                {"compatibility_profile", "reasoning_content"}
            ),
            unsupported_optional_parameters=frozenset(
                {"parallel_tool_calls", "strict", "reasoning_effort"}
            ),
        ),
        CompatibilityProfile.QWEN: ProviderProfileCapabilities(
            profile=CompatibilityProfile.QWEN,
            supports_streaming=True,
            supports_function_tools=True,
            supports_reasoning_continuation=False,
            supports_stream_usage=True,
            allowed_request_parameters=(
                _COMMON_REQUEST_PARAMETERS | {"stream_options"}
            ),
            allowed_provider_state_fields=frozenset(),
            unsupported_optional_parameters=frozenset(
                {"enable_thinking", "incremental_output", "reasoning_content"}
            ),
        ),
        CompatibilityProfile.CUSTOM: ProviderProfileCapabilities(
            profile=CompatibilityProfile.CUSTOM,
            supports_streaming=True,
            supports_function_tools=True,
            supports_reasoning_continuation=False,
            supports_stream_usage=False,
            allowed_request_parameters=_COMMON_REQUEST_PARAMETERS,
            allowed_provider_state_fields=frozenset(),
            unsupported_optional_parameters=frozenset(
                {
                    "enable_thinking",
                    "parallel_tool_calls",
                    "reasoning_content",
                    "stream_options",
                    "strict",
                }
            ),
        ),
    }
)


def get_profile_capabilities(
    profile: CompatibilityProfile,
) -> ProviderProfileCapabilities:
    try:
        return _PROFILE_CAPABILITIES[profile]
    except KeyError as exc:
        raise ProviderConfigurationError(
            "unknown_compatibility_profile",
            "The configured compatibility profile is not supported.",
        ) from exc


def list_profile_capabilities() -> tuple[ProviderProfileCapabilities, ...]:
    return tuple(_PROFILE_CAPABILITIES.values())


def resolve_stream_usage(
    profile: CompatibilityProfile,
    override: bool | None,
) -> bool:
    """Resolve effective stream_usage from profile capability or explicit override."""
    capabilities = get_profile_capabilities(profile)
    if override is not None:
        return override
    return capabilities.supports_stream_usage
