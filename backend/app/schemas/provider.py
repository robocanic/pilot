"""Validated capability descriptions for OpenAI-compatible provider profiles."""

from backend.app.common.provider import CompatibilityProfile
from pydantic import BaseModel, ConfigDict


class ProviderProfileCapabilities(BaseModel):
    """The conservative Phase 1 request and continuation-state surface."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile: CompatibilityProfile
    supports_streaming: bool
    supports_function_tools: bool
    supports_reasoning_continuation: bool
    supports_stream_usage: bool
    allowed_request_parameters: frozenset[str]
    allowed_provider_state_fields: frozenset[str]
    unsupported_optional_parameters: frozenset[str]
