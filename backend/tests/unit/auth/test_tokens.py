"""Opaque session token and CSRF derivation tests."""

import base64
import hashlib
import hmac

import pytest
from backend.app.auth import SessionToken, SessionTokenInvalid
from backend.app.auth.sessions import HmacTokenCodec
from backend.app.common.config import AuthSecretsSettings, AuthSettings


def _settings() -> AuthSettings:
    return AuthSettings(
        secrets=AuthSecretsSettings(
            session_digest_secret="unit-session-secret-with-at-least-32-bytes",
            csrf_derivation_secret="unit-csrf-secret-with-at-least-32-characters",
        )
    )


def test_token_codec_matches_frozen_base64url_and_hmac_domains() -> None:
    settings = _settings()
    codec = HmacTokenCodec(settings)
    raw = bytes(range(32))
    encoded = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    token = codec.parse(encoded)

    assert token.reveal() == encoded
    expected_digest = hmac.new(
        settings.secrets.session_digest_secret.get_secret_value().encode(),
        b"pilot-session-v1\0" + raw,
        hashlib.sha256,
    ).hexdigest()
    assert codec.digest(token).reveal() == expected_digest
    expected_csrf = (
        base64.urlsafe_b64encode(
            hmac.new(
                settings.secrets.csrf_derivation_secret.get_secret_value().encode(),
                b"pilot-csrf-v1\0" + raw,
                hashlib.sha256,
            ).digest()
        )
        .rstrip(b"=")
        .decode()
    )
    assert codec.csrf_token(token).reveal() == expected_csrf
    assert codec.verify_csrf(token, expected_csrf)
    assert not codec.verify_csrf(token, "B" * 43)


def test_generated_token_is_canonical_and_random() -> None:
    codec = HmacTokenCodec(_settings())
    first = codec.generate()
    second = codec.generate()

    assert len(first.reveal()) == 43
    assert first != second
    assert codec.parse(first.reveal()) == first


@pytest.mark.parametrize(
    "value",
    ["A" * 42, "A" * 43 + "=", "+" + "A" * 42, "_" * 43],
)
def test_parse_rejects_noncanonical_or_wrong_length_payload(value: str) -> None:
    with pytest.raises(SessionTokenInvalid):
        HmacTokenCodec(_settings()).parse(value)


def test_token_repr_never_contains_raw_value() -> None:
    value = "A" * 43
    assert value not in repr(SessionToken(value))
