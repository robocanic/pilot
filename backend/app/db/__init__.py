"""Public database package surface."""

from backend.app.db.base import Base, RecordStatus, UserRole
from backend.app.db.entities import (
    ConversationCursor,
    ConversationRecord,
    ConversationWithActiveTurn,
    CreateAssistantMessage,
    CreateConversation,
    CreateToolMessage,
    CreateTurn,
    CreateUserMessage,
    MessageRecord,
    TurnRecord,
    UnmatchedToolCall,
    UserRecord,
)
from backend.app.db.models import Conversation, Message, Turn, User
from backend.app.db.repositories import (
    ConversationRepository,
    MessageRepository,
    TurnRepository,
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
    "ConversationWithActiveTurn",
    "CreateAssistantMessage",
    "CreateConversation",
    "CreateToolMessage",
    "CreateTurn",
    "CreateUserMessage",
    "Message",
    "MessageRecord",
    "MessageRepository",
    "RecordStatus",
    "Turn",
    "TurnRecord",
    "TurnRepository",
    "UnmatchedToolCall",
    "User",
    "UserRecord",
    "UserRepository",
    "UserRole",
    "create_engine",
    "create_session_factory",
    "session_scope",
]
