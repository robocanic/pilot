"""Core application configuration and infrastructure-neutral utilities."""

from backend.app.core.config import Settings
from backend.app.core.errors import AppError

__all__ = ["AppError", "Settings"]
