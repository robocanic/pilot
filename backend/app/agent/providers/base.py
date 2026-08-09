"""Provider adapter registration and stable configuration failures."""

from backend.app.agent.contracts import BaseChatModelAdapter
from backend.app.agent.models import ProviderConfig
from backend.app.common.provider import CompatibilityProfile, ProviderName
from langchain_core.language_models import BaseChatModel


class ProviderConfigurationError(ValueError):
    """A stable, secret-free provider configuration failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ProviderAdapterRegistry:
    """Explicit registry for the supported provider/profile adapter pairs."""

    def __init__(self) -> None:
        self._adapters: dict[
            tuple[ProviderName, CompatibilityProfile],
            BaseChatModelAdapter,
        ] = {}

    def register(
        self,
        provider: ProviderName,
        profile: CompatibilityProfile,
        adapter: BaseChatModelAdapter,
    ) -> None:
        key = (provider, profile)
        if key in self._adapters:
            raise ProviderConfigurationError(
                "duplicate_provider_adapter",
                "An adapter is already registered for this provider profile.",
            )
        self._adapters[key] = adapter

    def resolve(
        self,
        provider: str,
        profile: str,
    ) -> BaseChatModelAdapter:
        try:
            provider_name = ProviderName(provider)
        except ValueError as exc:
            raise ProviderConfigurationError(
                "unknown_provider",
                "The configured provider is not supported.",
            ) from exc
        try:
            compatibility_profile = CompatibilityProfile(profile)
        except ValueError as exc:
            raise ProviderConfigurationError(
                "unknown_compatibility_profile",
                "The configured compatibility profile is not supported.",
            ) from exc

        try:
            return self._adapters[(provider_name, compatibility_profile)]
        except KeyError as exc:
            raise ProviderConfigurationError(
                "provider_adapter_not_registered",
                "No adapter is registered for the configured provider profile.",
            ) from exc

    def create_model(self, config: ProviderConfig) -> BaseChatModel:
        adapter = self.resolve(
            config.provider.value,
            config.compatibility_profile.value,
        )
        return adapter.create_model(config)
