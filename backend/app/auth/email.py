"""Locked-version email normalization adapter."""

from backend.app.auth.contracts import BaseEmailNormalizer
from backend.app.auth.models import EmailNormalizationError
from email_validator import EmailNotValidError, validate_email


class EmailNormalizer(BaseEmailNormalizer):
    """Normalize local account identifiers without DNS lookups."""

    def normalize(self, value: str) -> str:
        candidate = value.strip()
        if not candidate:
            raise EmailNormalizationError("email is invalid")
        try:
            result = validate_email(candidate, check_deliverability=False)
        except EmailNotValidError as error:
            raise EmailNormalizationError("email is invalid") from error
        return result.normalized
