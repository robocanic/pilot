"""Explicit infrastructure-neutral ports for local account authentication."""

from abc import ABC, abstractmethod

from backend.app.auth.models import (
    CsrfToken,
    IssuedSession,
    PasswordVerification,
    SessionCheck,
    SessionKeyDigest,
    SessionToken,
)
from pydantic import SecretStr


class BaseEmailNormalizer(ABC):
    @abstractmethod
    def normalize(self, value: str) -> str:
        """Validate and return the canonical account identifier."""


class BasePasswordHasher(ABC):
    @abstractmethod
    async def hash_password(self, password: str) -> SecretStr:
        """Validate and hash a password outside the event loop."""

    @abstractmethod
    async def verify_password(
        self,
        password: str,
        password_hash: SecretStr,
    ) -> PasswordVerification:
        """Verify a password without exposing the PHC string."""

    @abstractmethod
    async def verify_dummy(self, password: str) -> None:
        """Perform equivalent verification for a missing credential."""

    @abstractmethod
    async def aclose(self) -> None:
        """Stop accepting work and collect owned password jobs."""


class BaseTokenCodec(ABC):
    @abstractmethod
    def generate(self) -> SessionToken:
        """Generate one canonical 256-bit session token."""

    @abstractmethod
    def parse(self, value: str) -> SessionToken:
        """Parse one canonical token or raise SessionTokenInvalid."""

    @abstractmethod
    def digest(self, token: SessionToken) -> SessionKeyDigest:
        """Derive the private Redis key digest."""

    @abstractmethod
    def csrf_token(self, token: SessionToken) -> CsrfToken:
        """Derive the session-bound CSRF token."""

    @abstractmethod
    def verify_csrf(self, token: SessionToken, supplied: str) -> bool:
        """Compare a supplied CSRF token in constant time."""


class BaseSessionStore(ABC):
    @abstractmethod
    async def issue(
        self,
        *,
        user_id: int,
        old_token: SessionToken | None = None,
    ) -> IssuedSession:
        """Create a Session and rotate an optional current Session."""

    @abstractmethod
    async def active_check(self, token: SessionToken) -> SessionCheck:
        """Validate and renew active HTTP Session idle expiry."""

    @abstractmethod
    async def passive_check(self, token: SessionToken) -> SessionCheck:
        """Validate without extending expiry, for SSE revalidation."""

    @abstractmethod
    async def revoke(self, token: SessionToken) -> None:
        """Revoke the current Session; missing is successful."""
