"""Shared domain AppError factories reused across application services."""

from __future__ import annotations

from http import HTTPStatus

from backend.app.common.errors import AppError


def conversation_not_found() -> AppError:
    return AppError(
        code="conversation_not_found",
        message="Conversation not found.",
        http_status=HTTPStatus.NOT_FOUND,
    )


def turn_not_found() -> AppError:
    return AppError(
        code="turn_not_found",
        message="Turn not found.",
        http_status=HTTPStatus.NOT_FOUND,
    )


def turn_data_inconsistent() -> AppError:
    return AppError(
        code="turn_data_inconsistent",
        message="The requested turn data is inconsistent.",
        http_status=HTTPStatus.INTERNAL_SERVER_ERROR,
    )


def current_user_unavailable() -> AppError:
    return AppError(
        code="current_user_unavailable",
        message="The current user is unavailable.",
        http_status=HTTPStatus.SERVICE_UNAVAILABLE,
    )


def conversation_busy() -> AppError:
    return AppError(
        code="conversation_agent_busy",
        message="This conversation already has a running agent loop.",
        http_status=HTTPStatus.CONFLICT,
    )
