"""Common application configuration and infrastructure-neutral utilities."""

from backend.app.common.config import Settings
from backend.app.common.errors import AppError

__all__ = ["AppError", "Settings"]
