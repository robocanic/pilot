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
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def csrf_failed() -> AppError:
    return AppError(
        code="csrf_failed",
        message="The request could not be verified.",
        http_status=HTTPStatus.FORBIDDEN,
    )


async def validate_unsafe_request_metadata(request: Request) -> None:
    """Fail closed on body shape, Fetch Metadata, and cross-origin requests."""
    if request.method not in UNSAFE_METHODS:
        return
    settings = _settings(request)
    body = await request.body()
    if request.url.path.startswith("/api/v1/auth/") and len(body) > MAX_AUTH_JSON_BODY_BYTES:
        raise AppError(
            code="request_validation_failed",
            message="The request is invalid.",
            http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
        )
    if body:
        content_types = request.headers.getlist("content-type")
        if len(content_types) != 1 or not _is_json_content_type(content_types[0]):
            raise csrf_failed()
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


def read_session_token(
    request: Request,
    *,
    token_codec: BaseTokenCodec,
) -> SessionToken | None:
    """Read exactly one configured opaque session Cookie."""
    cookie_name = _settings(request).auth.cookie_name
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
    attributes = [
        f"{settings.auth.cookie_name}={token.reveal()}",
        "Path=/",
    ]
    if settings.auth.cookie_secure:
        attributes.append("Secure")
    attributes.extend(("HttpOnly", "SameSite=Strict"))
    response.headers.append(
        "Set-Cookie",
        "; ".join(attributes),
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    attributes = [
        f"{settings.auth.cookie_name}=",
        "Path=/",
        "Max-Age=0",
        "Expires=Thu, 01 Jan 1970 00:00:00 GMT",
    ]
    if settings.auth.cookie_secure:
        attributes.append("Secure")
    attributes.extend(("HttpOnly", "SameSite=Strict"))
    response.headers.append(
        "Set-Cookie",
        "; ".join(attributes),
    )


def mark_clear_session_cookie(request: Request) -> None:
    request.state.clear_auth_cookie = True


def apply_deferred_auth_headers(request: Request, response: Response) -> None:
    if bool(getattr(request.state, "clear_auth_cookie", False)):
        clear_session_cookie(response, _settings(request))
    if _is_auth_response_path(request.url.path):
        response.headers["Cache-Control"] = "no-store"


def _settings(request: Request) -> Settings:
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
