"""Golden HTTP security primitive tests."""

from __future__ import annotations

import pytest
from backend.app.api.errors import ErrorEnvelopeRoute
from backend.app.api.security import (
    clear_session_cookie,
    read_session_token,
    set_session_cookie,
    verify_csrf_header,
)
from backend.app.auth.models import SessionTokenInvalid
from backend.app.auth.sessions import HmacTokenCodec
from backend.app.common.config import Settings
from fastapi import APIRouter, FastAPI, Request, Response
from httpx import ASGITransport, AsyncClient
from starlette.types import Scope

_TOKEN = "A" * 43


def test_cookie_headers_match_local_and_secure_golden(settings: Settings) -> None:
    codec = HmacTokenCodec(settings.auth)
    token = codec.parse(_TOKEN)
    local_set = Response()
    local_clear = Response()
    set_session_cookie(local_set, token, settings)
    clear_session_cookie(local_clear, settings)

    assert local_set.headers["set-cookie"] == (
        f"pilot_session={_TOKEN}; Path=/; HttpOnly; SameSite=Strict"
    )
    assert local_clear.headers["set-cookie"] == (
        "pilot_session=; Path=/; Max-Age=0; "
        "Expires=Thu, 01 Jan 1970 00:00:00 GMT; HttpOnly; SameSite=Strict"
    )

    secure_cookie = settings.auth.cookie.model_copy(
        update={"name": "__Host-pilot_session", "secure": True}
    )
    secure_auth = settings.auth.model_copy(update={"cookie": secure_cookie})
    secure_settings = settings.model_copy(update={"auth": secure_auth})
    secure_set = Response()
    secure_clear = Response()
    set_session_cookie(secure_set, token, secure_settings)
    clear_session_cookie(secure_clear, secure_settings)
    assert secure_set.headers["set-cookie"] == (
        f"__Host-pilot_session={_TOKEN}; Path=/; Secure; HttpOnly; SameSite=Strict"
    )
    assert secure_clear.headers["set-cookie"] == (
        "__Host-pilot_session=; Path=/; Max-Age=0; "
        "Expires=Thu, 01 Jan 1970 00:00:00 GMT; Secure; HttpOnly; SameSite=Strict"
    )


@pytest.mark.asyncio
async def test_same_origin_pipeline_accepts_origin_and_referer_only(
    settings: Settings,
) -> None:
    app = FastAPI()
    app.state.settings = settings
    router = APIRouter(route_class=ErrorEnvelopeRoute)

    @router.post("/api/v1/check")
    async def post_check() -> dict[str, bool]:
        return {"ok": True}

    @router.delete("/api/v1/check")
    async def delete_check() -> Response:
        return Response(status_code=204)

    app.include_router(router)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        valid = await client.post(
            "/api/v1/check",
            json={},
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        referer = await client.delete(
            "/api/v1/check",
            headers={"Referer": "http://127.0.0.1:8000/app"},
        )
        bad_origin = await client.post(
            "/api/v1/check",
            json={},
            headers={
                "Origin": "http://evil.example",
                "Referer": "http://127.0.0.1:8000/app",
            },
        )
        missing = await client.post("/api/v1/check", json={})
        same_site = await client.post(
            "/api/v1/check",
            json={},
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Sec-Fetch-Site": "same-site",
            },
        )

    assert valid.status_code == 200
    assert referer.status_code == 204
    for response in (bad_origin, missing, same_site):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "csrf_failed"


def test_cookie_and_csrf_headers_must_be_unique_and_canonical(
    settings: Settings,
) -> None:
    codec = HmacTokenCodec(settings.auth)
    request = _request(
        settings,
        headers=(
            (b"cookie", f"pilot_session={_TOKEN}".encode()),
            (b"x-csrf-token", codec.csrf_token(codec.parse(_TOKEN)).reveal().encode()),
        ),
    )
    token = read_session_token(request, token_codec=codec)
    assert token is not None
    verify_csrf_header(request, token=token, token_codec=codec)

    duplicate_cookie = _request(
        settings,
        headers=(
            (
                b"cookie",
                f"pilot_session={_TOKEN}; pilot_session={'B' * 43}".encode(),
            ),
        ),
    )
    with pytest.raises(SessionTokenInvalid):
        read_session_token(duplicate_cookie, token_codec=codec)

    duplicate_csrf = _request(
        settings,
        headers=(
            (b"x-csrf-token", codec.csrf_token(token).reveal().encode()),
            (b"x-csrf-token", codec.csrf_token(token).reveal().encode()),
        ),
    )
    with pytest.raises(Exception) as captured:
        verify_csrf_header(duplicate_csrf, token=token, token_codec=codec)
    assert getattr(captured.value, "code", None) == "csrf_failed"


def _request(
    settings: Settings,
    *,
    headers: tuple[tuple[bytes, bytes], ...],
) -> Request:
    app = FastAPI()
    app.state.settings = settings
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/check",
        "raw_path": b"/api/v1/check",
        "query_string": b"",
        "root_path": "",
        "headers": list(headers),
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "app": app,
        "state": {},
    }
    return Request(scope)
