"""Cookie, same-origin, request-body, and CSRF HTTP security primitives."""

from __future__ import annotations

from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from urllib.parse import SplitResult, urlsplit

from backend.app.auth import BaseTokenCodec, SessionToken
from backend.app.auth.models import SessionTokenInvalid
from backend.app.common.config import Settings
from backend.app.common.errors import AppError
from fastapi import Request, Response

MAX_AUTH_JSON_BODY_BYTES = 4 * 1024
MAX_API_JSON_BODY_BYTES = 2 * 1024 * 1024
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def csrf_failed() -> AppError:
    return AppError(
        code="csrf_failed",
        message="The request could not be verified.",
        http_status=HTTPStatus.FORBIDDEN,
    )


def _body_too_large_error() -> AppError:
    return AppError(
        code="request_validation_failed",
        message="The request is invalid.",
        http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
    )


async def _read_bounded_body(request: Request, *, max_bytes: int) -> bytes:
    """Read and cache the request body incrementally without unbounded buffering."""
    cached = getattr(request, "_body", None)
    if isinstance(cached, bytes):
        if len(cached) > max_bytes:
            raise _body_too_large_error()
        return cached

    content_lengths = request.headers.getlist("content-length")
    if len(content_lengths) > 1:
        raise _body_too_large_error()
    if len(content_lengths) == 1:
        try:
            declared = int(content_lengths[0].strip())
        except ValueError as error:
            raise _body_too_large_error() from error
        if declared < 0 or declared > max_bytes:
            raise _body_too_large_error()

    buffer = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buffer) + len(chunk) > max_bytes:
            raise _body_too_large_error()
        buffer.extend(chunk)
    body = bytes(buffer)
    request._body = body
    return body


async def validate_unsafe_request_metadata(request: Request) -> None:
    """Fail closed on Fetch Metadata, cross-origin headers, and bounded request body shape."""
    if request.method not in UNSAFE_METHODS:
        return
    settings = get_settings(request)

    fetch_sites = request.headers.getlist("sec-fetch-site")
    if fetch_sites and (len(fetch_sites) != 1 or fetch_sites[0] != "same-origin"):
        raise csrf_failed()
    expected = _origin(urlsplit(str(settings.application.base_url)), allow_path=True)
    origins = request.headers.getlist("origin")
    if origins:
        if len(origins) != 1 or origins[0] == "null":
            raise csrf_failed()
        try:
            supplied = _origin(urlsplit(origins[0]), allow_path=False)
        except ValueError as error:
            raise csrf_failed() from error
    else:
        referers = request.headers.getlist("referer")
        if len(referers) != 1:
            raise csrf_failed()
        try:
            supplied = _origin(urlsplit(referers[0]), allow_path=True)
        except ValueError as error:
            raise csrf_failed() from error
    if supplied != expected:
        raise csrf_failed()

    max_bytes = (
        MAX_AUTH_JSON_BODY_BYTES
        if request.url.path.startswith("/api/v1/auth/")
        else MAX_API_JSON_BODY_BYTES
    )
    body = await _read_bounded_body(request, max_bytes=max_bytes)
    if body:
        content_types = request.headers.getlist("content-type")
        if len(content_types) != 1 or not _is_json_content_type(content_types[0]):
            raise csrf_failed()


def read_session_token(
    request: Request,
    *,
    token_codec: BaseTokenCodec,
) -> SessionToken | None:
    """Read exactly one configured opaque session Cookie."""
    cookie_name = get_settings(request).auth.cookie.name
    values: list[str] = []
    for header in request.headers.getlist("cookie"):
        occurrences = sum(
            1 for segment in header.split(";") if segment.partition("=")[0].strip() == cookie_name
        )
        if occurrences > 1:
            raise SessionTokenInvalid("session cookie must be unique")
        parsed = SimpleCookie()
        try:
            parsed.load(header)
        except CookieError as error:
            raise SessionTokenInvalid("cookie header is malformed") from error
        morsel = parsed.get(cookie_name)
        if morsel is not None:
            values.append(morsel.value)
    if not values:
        return None
    if len(values) != 1:
        raise SessionTokenInvalid("session cookie must be unique")
    return token_codec.parse(values[0])


def verify_csrf_header(
    request: Request,
    *,
    token: SessionToken,
    token_codec: BaseTokenCodec,
) -> None:
    values = request.headers.getlist("x-csrf-token")
    if len(values) != 1 or not token_codec.verify_csrf(token, values[0]):
        raise csrf_failed()


def set_session_cookie(response: Response, token: SessionToken, settings: Settings) -> None:
    _append_session_cookie(response, settings, value=token.reveal(), extra_attributes=())


def clear_session_cookie(response: Response, settings: Settings) -> None:
    _append_session_cookie(
        response,
        settings,
        value="",
        extra_attributes=(
            "Max-Age=0",
            "Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        ),
    )


def _append_session_cookie(
    response: Response,
    settings: Settings,
    *,
    value: str,
    extra_attributes: tuple[str, ...],
) -> None:
    attributes = [
        f"{settings.auth.cookie.name}={value}",
        "Path=/",
        *extra_attributes,
    ]
    if settings.auth.cookie.secure:
        attributes.append("Secure")
    attributes.extend(("HttpOnly", "SameSite=Strict"))
    response.headers.append("Set-Cookie", "; ".join(attributes))


def mark_clear_session_cookie(request: Request) -> None:
    request.state.clear_auth_cookie = True


def apply_deferred_auth_headers(request: Request, response: Response) -> None:
    if bool(getattr(request.state, "clear_auth_cookie", False)):
        clear_session_cookie(response, get_settings(request))
    if _is_auth_response_path(request.url.path):
        response.headers["Cache-Control"] = "no-store"


def get_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("application Settings are not configured")
    return settings


def _is_json_content_type(value: str | None) -> bool:
    if value is None:
        return False
    parts = [part.strip() for part in value.split(";")]
    if not parts or parts[0].casefold() != "application/json":
        return False
    parameters = parts[1:]
    return len(parameters) <= 1 and all(
        parameter.casefold().replace(" ", "") == "charset=utf-8" for parameter in parameters
    )


def _origin(url: SplitResult, *, allow_path: bool) -> tuple[str, str, int]:
    scheme = url.scheme.casefold()
    if scheme not in {"http", "https"} or url.username is not None or url.password is not None:
        raise ValueError("invalid origin")
    if url.hostname is None or url.query or url.fragment:
        raise ValueError("invalid origin")
    if not allow_path and url.path not in {"", "/"}:
        raise ValueError("origin must not have a path")
    try:
        port = url.port
    except ValueError as error:
        raise ValueError("invalid origin port") from error
    return scheme, url.hostname.casefold(), port or (443 if scheme == "https" else 80)


def _is_auth_response_path(path: str) -> bool:
    return path == "/api/v1/bootstrap" or path.startswith("/api/v1/auth/")
