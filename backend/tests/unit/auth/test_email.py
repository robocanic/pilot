"""Email normalization contract tests."""

import pytest
from backend.app.auth import EmailNormalizationError, EmailNormalizer


def test_email_normalizer_trims_and_normalizes_domain() -> None:
    assert EmailNormalizer().normalize(" User@Example.COM \n") == "User@example.com"


def test_email_normalizer_normalizes_unicode_domain() -> None:
    assert EmailNormalizer().normalize("User@Ｄｏｍａｉｎ.com") == "User@domain.com"


@pytest.mark.parametrize("value", ["", "not-an-email", "user@localhost"])
def test_email_normalizer_rejects_invalid_values(value: str) -> None:
    with pytest.raises(EmailNormalizationError, match="email is invalid"):
        EmailNormalizer().normalize(value)
