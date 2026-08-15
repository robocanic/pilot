"""HTTP API package."""

from backend.app.api.dependencies import (
    BaseCurrentUserProvider,
    RepositoryConversationStreamAccess,
    SessionCurrentUserProvider,
    TaskScopedRedisAgentEventSink,
    UUIDCompletionIdFactory,
    configure_http_api,
    get_authenticated_session,
    get_current_user_id,
)
from backend.app.api.errors import ErrorEnvelopeRoute
from backend.app.api.router import api_router, build_api_router

__all__ = [
    "BaseCurrentUserProvider",
    "ErrorEnvelopeRoute",
    "RepositoryConversationStreamAccess",
    "SessionCurrentUserProvider",
    "TaskScopedRedisAgentEventSink",
    "UUIDCompletionIdFactory",
    "api_router",
    "build_api_router",
    "configure_http_api",
    "get_authenticated_session",
    "get_current_user_id",
]
