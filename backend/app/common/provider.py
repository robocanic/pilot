"""Provider identifiers shared by configuration and Agent runtime boundaries."""

from enum import StrEnum


class ProviderName(StrEnum):
    """Supported model provider protocols."""

    OPENAI_CHAT_COMPLETIONS = "openai_chat_completions"


class CompatibilityProfile(StrEnum):
    """Supported OpenAI-compatible provider behavior profiles."""

    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"
    CUSTOM = "custom"
