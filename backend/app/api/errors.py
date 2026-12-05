"""Request correlation and stable HTTP error rendering."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Coroutine
from http import HTTPStatus
from uuid import uuid4

from backend.app.api.security import (
    apply_deferred_auth_headers,
    validate_unsafe_request_metadata,
)
from backend.app.common.errors import AppError
from backend.app.schemas.error import ErrorEnvelope, PublicError
from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

REQUEST_ID_HEADER = "X-Request-ID"
API_FALLBACK_METHODS = (
    "GET",
    "HEAD",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "OPTIONS",
    "TRACE",
)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_LOGGER = logging.getLogger(__name__)


def request_validation_failed() -> AppError:
    return AppError(
        code="request_validation_failed",
        message="The request is invalid.",
        http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
    )


def auth_service_unavailable() -> AppError:
    return AppError(
        code="auth_service_unavailable",
        message="Authentication is temporarily unavailable.",
        http_status=HTTPStatus.SERVICE_UNAVAILABLE,
    )


def route_not_found() -> AppError:
    return AppError(
        code="route_not_found",
        message="API route not found.",
        http_status=HTTPStatus.NOT_FOUND,
    )


def method_not_allowed() -> AppError:
    return AppError(
        code="method_not_allowed",
        message="The request method is not allowed for this resource.",
        http_status=HTTPStatus.METHOD_NOT_ALLOWED,
    )


class ErrorEnvelopeRoute(APIRoute):
    """Render route and request validation failures with one public envelope."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[object, object, Response]]:
        original = super().get_route_handler()

        async def envelope_handler(request: Request) -> Response:
            request_id = _request_id(request)
            try:
                await validate_unsafe_request_metadata(request)
                response = await original(request)
            except RequestValidationError:
                response = _error_response(
                    status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
                    code="request_validation_failed",
                    message="The request is invalid.",
                    request_id=request_id,
                )
            except AppError as exc:
                response = _error_response(
                    status_code=exc.http_status or HTTPStatus.INTERNAL_SERVER_ERROR,
                    code=exc.code,
                    message=exc.message,
                    request_id=request_id,
                )
            except Exception as exc:
                _LOGGER.error(
                    "Unhandled API exception request_id=%s exception_chain=%s",
                    request_id,
                    _exception_chain_types(exc),
                )
                response = _error_response(
                    status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                    code="internal_server_error",
                    message="The request could not be completed.",
                    request_id=request_id,
                )
            response.headers[REQUEST_ID_HEADER] = request_id
            apply_deferred_auth_headers(request, response)
            return response

        return envelope_handler


def document_error_responses(
    router: APIRouter,
    *status_codes: int | HTTPStatus,
) -> None:
    """Attach the stable envelope model to generated OpenAPI operations."""
    for route in router.routes:
        if isinstance(route, APIRoute):
            for status_code in status_codes:
                route.responses[int(status_code)] = {
                    "model": ErrorEnvelope,
                    "description": HTTPStatus(int(status_code)).phrase,
                }


def _request_id(request: Request) -> str:
    candidate = request.headers.get(REQUEST_ID_HEADER)
    if candidate is not None and _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return f"req_{uuid4().hex}"


def _exception_chain_types(error: Exception) -> str:
    """Record exception classes without leaking raw exception messages."""
    names: list[str] = []
    current: BaseException | None = error
    while current is not None and len(names) < 10:
        names.append(type(current).__name__)
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return " <- ".join(names)


def _error_response(
    *,
    status_code: int | HTTPStatus,
    code: str,
    message: str,
    request_id: str,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        error=PublicError(
            code=code,
            message=message,
            request_id=request_id,
        )
    )
    return JSONResponse(
        status_code=int(status_code),
        content=envelope.model_dump(mode="json"),
    )
