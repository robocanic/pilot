"""Local account authentication primitives and ports."""

from backend.app.auth.contracts import (
    BaseEmailNormalizer,
    BasePasswordHasher,
    BaseSessionStore,
    BaseTokenCodec,
)
from backend.app.auth.email import EmailNormalizer
from backend.app.auth.models import (
    AuthServiceUnavailable,
    CsrfToken,
    EmailNormalizationError,
    IssuedSession,
    PasswordPolicyViolation,
    PasswordVerification,
    SessionCheck,
    SessionCheckStatus,
    SessionKeyDigest,
    SessionToken,
    SessionTokenInvalid,
)
from backend.app.auth.passwords import BoundedArgon2PasswordHasher, PasswordPolicy

__all__ = [
    "AuthServiceUnavailable",
    "BaseEmailNormalizer",
    "BasePasswordHasher",
    "BaseSessionStore",
    "BaseTokenCodec",
    "BoundedArgon2PasswordHasher",
    "CsrfToken",
    "EmailNormalizationError",
    "EmailNormalizer",
    "IssuedSession",
    "PasswordPolicy",
    "PasswordPolicyViolation",
    "PasswordVerification",
    "SessionCheck",
    "SessionCheckStatus",
    "SessionKeyDigest",
    "SessionToken",
    "SessionTokenInvalid",
]
