"""Authentication value redaction and invariant tests."""

import pytest
from backend.app.auth import (
    CsrfToken,
    SessionCheck,
    SessionCheckStatus,
    SessionKeyDigest,
    SessionToken,
    SessionTokenInvalid,
)

TOKEN = "A" * 43
DIGEST = "a" * 64


def test_sensitive_auth_values_are_redacted() -> None:
    token = SessionToken(TOKEN)
    csrf = CsrfToken(TOKEN)
    digest = SessionKeyDigest(DIGEST)

    assert TOKEN not in repr(token)
    assert TOKEN not in repr(csrf)
    assert DIGEST not in repr(digest)
    assert token.reveal() == TOKEN


@pytest.mark.parametrize("value", ["", "A" * 42, "A" * 43 + "=", "+" + "A" * 42])
def test_session_token_rejects_noncanonical_values(value: str) -> None:
    with pytest.raises(SessionTokenInvalid):
        SessionToken(value)


def test_valid_session_requires_all_private_state() -> None:
    with pytest.raises(ValueError, match="valid sessions require"):
        SessionCheck(status=SessionCheckStatus.VALID)


def test_invalid_session_cannot_expose_user() -> None:
    with pytest.raises(ValueError, match="invalid sessions cannot expose"):
        SessionCheck(status=SessionCheckStatus.MISSING, user_id=1)
