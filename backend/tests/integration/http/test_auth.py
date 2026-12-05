"""Phase 1.1 authentication HTTP contract integration tests."""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from backend.app.api.dependencies import SessionCurrentUserProvider
from backend.app.auth import (
    AuthServiceUnavailable,
    EmailNormalizer,
    PasswordVerification,
    SessionCheck,
    SessionToken,
)
from backend.app.auth.sessions import HmacTokenCodec
from backend.app.common.config import Settings
from backend.app.db import AsyncSessionFactory, UserRepository, session_scope
from backend.app.services.authentication import AuthenticationService
from backend.tests.fakes.auth import FakePasswordHasher, FakeSessionStore
from fastapi import FastAPI
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

_PASSWORD = "correct horse battery staple"
_REGISTER = {
    "email": " User@Example.COM ",
    "display_name": " Pilot User ",
    "password": _PASSWORD,
}


class UnavailableSessionStore(FakeSessionStore):
    async def active_check(self, token: SessionToken) -> SessionCheck:
        del token
        raise AuthServiceUnavailable("test session failure")

    async def passive_check(self, token: SessionToken) -> SessionCheck:
        del token
        raise AuthServiceUnavailable("test session failure")


async def test_register_protected_access_logout_and_login_rotation(
    anonymous_http_client: AsyncClient,
) -> None:
    client = anonymous_http_client
    registered = await client.post("/api/v1/auth/register", json=_REGISTER)

    assert registered.status_code == 201
    body = registered.json()
    assert body == {
        "user": {
            "id": body["user"]["id"],
            "email": "User@example.com",
            "display_name": "Pilot User",
            "role": "user",
        },
        "csrf_token": body["csrf_token"],
        "config": {"max_message_length": 32768},
    }
    assert "password_hash" not in registered.text
    assert "$argon2id$fake" not in registered.text
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", body["csrf_token"])
    assert registered.headers["cache-control"] == "no-store"
    cookie = registered.headers["set-cookie"]
    assert cookie.startswith("pilot_session=")
    assert "; Path=/" in cookie
    assert "; HttpOnly" in cookie
    assert "; SameSite=Strict" in cookie
    assert "Secure" not in cookie
    assert "Domain=" not in cookie
    assert "Max-Age=" not in cookie
    assert "Expires=" not in cookie

    client.headers["X-CSRF-Token"] = body["csrf_token"]
    created = await client.post(
        "/api/v1/conversations",
        json={"content": "hello", "client_message_id": str(uuid4())},
    )
    assert created.status_code == 202

    rejected_logout = await client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": "B" * 43},
    )
    assert rejected_logout.status_code == 403
    assert "set-cookie" not in rejected_logout.headers
    assert (await client.get("/api/v1/bootstrap")).status_code == 200

    old_cookie = client.cookies.get("pilot_session")
    logged_out = await client.post("/api/v1/auth/logout")
    assert logged_out.status_code == 204
    assert "Max-Age=0" in logged_out.headers["set-cookie"]
    assert "Thu, 01 Jan 1970 00:00:00 GMT" in logged_out.headers["set-cookie"]

    missing = await client.get("/api/v1/bootstrap")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "auth_required"
    assert "Max-Age=0" in missing.headers["set-cookie"]

    logged_in = await client.post(
        "/api/v1/auth/login",
        json={"email": "user@example.com", "password": _PASSWORD},
    )
    assert logged_in.status_code == 200
    assert client.cookies.get("pilot_session") != old_cookie


async def test_auth_errors_are_stable_and_do_not_disclose_credentials(
    anonymous_http_client: AsyncClient,
    password_hasher: FakePasswordHasher,
) -> None:
    first = await anonymous_http_client.post("/api/v1/auth/register", json=_REGISTER)
    assert first.status_code == 201
    duplicate = await anonymous_http_client.post("/api/v1/auth/register", json=_REGISTER)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "email_unavailable"

    password_hasher.verification = PasswordVerification(is_valid=False)
    wrong = await anonymous_http_client.post(
        "/api/v1/auth/login",
        json={"email": "user@example.com", "password": "wrong-password-value"},
    )
    unknown = await anonymous_http_client.post(
        "/api/v1/auth/login",
        json={"email": "missing@example.com", "password": "wrong-password-value"},
    )
    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_credentials"
        assert "example.com" not in response.text
        assert "wrong-password" not in response.text


@pytest.mark.parametrize(
    ("path", "password"),
    [
        ("register", "x" * 7),
        ("register", "x" * 33),
        ("login", "x" * 7),
        ("login", "x" * 33),
    ],
)
async def test_auth_password_length_boundaries_are_enforced(
    path: str,
    password: str,
    anonymous_http_client: AsyncClient,
) -> None:
    body = (
        {**_REGISTER, "password": password}
        if path == "register"
        else {"email": "user@example.com", "password": password}
    )

    response = await anonymous_http_client.post(f"/api/v1/auth/{path}", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_failed"


async def test_same_origin_content_type_and_csrf_fail_before_business_write(
    anonymous_http_client: AsyncClient,
    http_session_factory: AsyncSessionFactory,
    password_hasher: FakePasswordHasher,
) -> None:
    bad_origin = await anonymous_http_client.post(
        "/api/v1/auth/register",
        json=_REGISTER,
        headers={"Origin": "http://evil.example"},
    )
    bad_fetch_site = await anonymous_http_client.post(
        "/api/v1/auth/register",
        json=_REGISTER,
        headers={"Sec-Fetch-Site": "same-site"},
    )
    form = await anonymous_http_client.post(
        "/api/v1/auth/register",
        content=b"email=user@example.com",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    oversized = await anonymous_http_client.post(
        "/api/v1/auth/register",
        content=b"x" * 4097,
        headers={"Content-Type": "application/json"},
    )
    assert [response.status_code for response in (bad_origin, bad_fetch_site, form)] == [
        403,
        403,
        403,
    ]
    assert oversized.status_code == 422
    assert password_hasher.hash_calls == 0
    async with session_scope(http_session_factory) as session:
        assert (
            await UserRepository(session).get_normal_by_normalized_email("user@example.com") is None
        )


async def test_logout_missing_session_is_idempotent_but_rejects_a_body(
    anonymous_http_client: AsyncClient,
) -> None:
    missing = await anonymous_http_client.post("/api/v1/auth/logout")
    assert missing.status_code == 204
    assert "Max-Age=0" in missing.headers["set-cookie"]

    with_body = await anonymous_http_client.post(
        "/api/v1/auth/logout",
        json={},
    )
    assert with_body.status_code == 422
    assert with_body.json()["error"]["code"] == "request_validation_failed"


async def test_auth_infrastructure_failure_is_503_without_cookie_clear(
    anonymous_http_client: AsyncClient,
    http_app: FastAPI,
    settings: Settings,
    http_session_factory: AsyncSessionFactory,
) -> None:
    registered = await anonymous_http_client.post("/api/v1/auth/register", json=_REGISTER)
    assert registered.status_code == 201
    codec = HmacTokenCodec(settings.auth)
    unavailable = AuthenticationService(
        http_session_factory,
        EmailNormalizer(),
        FakePasswordHasher(),
        UnavailableSessionStore(),
        codec,
    )
    http_app.state.authentication_service = unavailable
    http_app.state.auth_token_codec = codec
    http_app.state.current_user_provider = SessionCurrentUserProvider(
        unavailable,
        codec,
    )

    bootstrap = await anonymous_http_client.get("/api/v1/bootstrap")
    logout = await anonymous_http_client.post("/api/v1/auth/logout")
    for response in (bootstrap, logout):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "auth_service_unavailable"
        assert "set-cookie" not in response.headers
