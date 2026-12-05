"""Public construction surface for Phase 1 provider adapters."""

from backend.app.agent.providers.base import (
    ProviderAdapterRegistry,
    ProviderConfigurationError,
)
from backend.app.agent.providers.openai_chat_completions import (
    OpenAIChatCompletionsAdapter,
    create_provider_registry,
    supported_profiles,
)
from backend.app.agent.providers.profiles import (
    get_profile_capabilities,
    list_profile_capabilities,
    resolve_stream_usage,
)

__all__ = [
    "OpenAIChatCompletionsAdapter",
    "ProviderAdapterRegistry",
    "ProviderConfigurationError",
    "create_provider_registry",
    "get_profile_capabilities",
    "list_profile_capabilities",
    "resolve_stream_usage",
    "supported_profiles",
]
