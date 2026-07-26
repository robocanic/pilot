"""Public database package surface."""

from backend.app.db.base import Base, RecordStatus, UserRole
from backend.app.db.entities import (
    ConversationCursor,
    ConversationRecord,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateUserMessage,
    MessageRecord,
    UnmatchedToolCall,
    UserRecord,
)
from backend.app.db.models import Conversation, Message, User
from backend.app.db.repositories import (
    ConversationRepository,
    MessageRepository,
    UserRepository,
)
from backend.app.db.session import (
    AsyncSessionFactory,
    create_engine,
    create_session_factory,
    session_scope,
)

__all__ = [
    "AsyncSessionFactory",
    "Base",
    "Conversation",
    "ConversationCursor",
    "ConversationRecord",
    "ConversationRepository",
    "CreateAssistantMessage",
    "CreateConversation",
    "CreateToolMessage",
    "CreateUserMessage",
    "Message",
    "MessageRecord",
    "MessageRepository",
    "RecordStatus",
    "UnmatchedToolCall",
    "User",
    "UserRecord",
    "UserRepository",
    "UserRole",
    "create_engine",
    "create_session_factory",
    "session_scope",
]
