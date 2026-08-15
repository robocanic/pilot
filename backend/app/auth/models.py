"""Infrastructure-neutral authentication values and stable internal failures."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")
_DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class AuthModel(BaseModel):
    """Strict immutable value crossing an authentication port."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class AuthServiceUnavailable(Exception):
    """An authentication dependency cannot safely accept more work."""


class EmailNormalizationError(ValueError):
    """An email address is not a valid local account identifier."""


class PasswordPolicyViolation(ValueError):
    """A candidate password violates the frozen local password policy."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class SessionTokenInvalid(ValueError):
    """A browser session token is not canonical."""


@dataclass(frozen=True, slots=True)
class SessionToken:
    """Redacted canonical browser session token."""

    _value: str

    def __post_init__(self) -> None:
        if _TOKEN_PATTERN.fullmatch(self._value) is None:
            raise SessionTokenInvalid("session token must be canonical base64url")

    def reveal(self) -> str:
        """Reveal only at the Cookie/session adapter boundary."""
        return self._value

    def __repr__(self) -> str:
        return "SessionToken('**********')"


@dataclass(frozen=True, slots=True)
class CsrfToken:
    """Redacted session-bound CSRF token."""

    _value: str

    def __post_init__(self) -> None:
        if _TOKEN_PATTERN.fullmatch(self._value) is None:
            raise ValueError("CSRF token must be canonical base64url")

    def reveal(self) -> str:
        """Reveal only in an authenticated HTTP response/header comparison."""
        return self._value

    def __repr__(self) -> str:
        return "CsrfToken('**********')"


@dataclass(frozen=True, slots=True)
class SessionKeyDigest:
    """Redacted HMAC digest used to address a Redis Session."""

    _value: str

    def __post_init__(self) -> None:
        if _DIGEST_PATTERN.fullmatch(self._value) is None:
            raise ValueError("session digest must be lowercase SHA-256 hex")

    def reveal(self) -> str:
        """Reveal only while constructing the private Redis key."""
        return self._value

    def __repr__(self) -> str:
        return "SessionKeyDigest('**********')"


class PasswordVerification(AuthModel):
    is_valid: bool
    needs_rehash: bool = False
    invalid_hash: bool = False

    @model_validator(mode="after")
    def validate_result(self) -> PasswordVerification:
        if not self.is_valid and self.needs_rehash:
            raise ValueError("an invalid password cannot require rehash")
        if self.is_valid and self.invalid_hash:
            raise ValueError("a valid password cannot have an invalid hash")
        return self


class SessionCheckStatus(StrEnum):
    VALID = "valid"
    MISSING = "missing"
    EXPIRED = "expired"
    CORRUPT = "corrupt"


class SessionCheck(AuthModel):
    status: SessionCheckStatus
    user_id: int | None = Field(default=None, gt=0)
    key_digest: SessionKeyDigest | None = None
    remaining_ttl_ms: int | None = Field(default=None, gt=0)
    last_seen_updated: bool = False

    @model_validator(mode="after")
    def validate_state(self) -> SessionCheck:
        if self.status is SessionCheckStatus.VALID:
            if self.user_id is None or self.key_digest is None or self.remaining_ttl_ms is None:
                raise ValueError("valid sessions require user, digest, and TTL")
        elif any(
            value is not None for value in (self.user_id, self.key_digest, self.remaining_ttl_ms)
        ):
            raise ValueError("invalid sessions cannot expose session data")
        return self


class IssuedSession(AuthModel):
    token: SessionToken
    key_digest: SessionKeyDigest
    csrf_token: CsrfToken
