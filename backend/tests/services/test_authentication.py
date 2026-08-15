"""Authentication service public failure/value contracts."""

from datetime import UTC, datetime

from backend.app.auth import CsrfToken, SessionKeyDigest, SessionToken
from backend.app.db import RecordStatus, UserRecord, UserRole
from backend.app.services.authentication import AuthenticatedSession
from pydantic import SecretStr


def test_authenticated_session_redacts_all_private_values() -> None:
    result = AuthenticatedSession(
        user=UserRecord(
            id=1,
            email="user@example.com",
            display_name="User",
            role=UserRole.USER,
            status=RecordStatus.NORMAL,
            created_at=datetime(2026, 8, 9, tzinfo=UTC),
            updated_at=datetime(2026, 8, 9, tzinfo=UTC),
            password_hash=SecretStr("$argon2id$private-hash"),
        ),
        token=SessionToken("A" * 43),
        key_digest=SessionKeyDigest("a" * 64),
        csrf_token=CsrfToken("B" * 43),
    )

    representation = repr(result)
    assert "A" * 43 not in representation
    assert "B" * 43 not in representation
    assert "a" * 64 not in representation
    assert "$argon2id$private-hash" not in representation
