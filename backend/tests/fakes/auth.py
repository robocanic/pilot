"""Controllable local-authentication fakes for service and HTTP tests."""

from backend.app.auth import (
    BasePasswordHasher,
    BaseSessionStore,
    IssuedSession,
    PasswordVerification,
    SessionCheck,
    SessionCheckStatus,
    SessionKeyDigest,
    SessionToken,
)
from backend.app.auth.models import CsrfToken
from pydantic import SecretStr


class FakePasswordHasher(BasePasswordHasher):
    def __init__(self) -> None:
        self.hash_result = SecretStr("$argon2id$fake")
        self.verification = PasswordVerification(is_valid=True)
        self.hash_calls = 0
        self.verify_calls = 0
        self.dummy_calls = 0
        self.closed = False

    async def hash_password(self, password: str) -> SecretStr:
        del password
        self.hash_calls += 1
        return self.hash_result

    async def verify_password(
        self,
        password: str,
        password_hash: SecretStr,
    ) -> PasswordVerification:
        del password, password_hash
        self.verify_calls += 1
        return self.verification

    async def verify_dummy(self, password: str) -> None:
        del password
        self.dummy_calls += 1

    async def aclose(self) -> None:
        self.closed = True


class FakeSessionStore(BaseSessionStore):
    def __init__(self) -> None:
        self.issued = IssuedSession(
            token=SessionToken("A" * 43),
            key_digest=SessionKeyDigest("a" * 64),
            csrf_token=CsrfToken("B" * 43),
        )
        self.check = SessionCheck(
            status=SessionCheckStatus.VALID,
            user_id=1,
            key_digest=self.issued.key_digest,
            remaining_ttl_ms=1_000,
        )
        self.issue_calls = 0
        self.revoke_calls = 0

    async def issue(
        self,
        *,
        user_id: int,
        old_token: SessionToken | None = None,
    ) -> IssuedSession:
        del user_id, old_token
        self.issue_calls += 1
        return self.issued

    async def active_check(self, token: SessionToken) -> SessionCheck:
        del token
        return self.check

    async def passive_check(self, token: SessionToken) -> SessionCheck:
        del token
        return self.check

    async def revoke(self, token: SessionToken) -> None:
        del token
        self.revoke_calls += 1
