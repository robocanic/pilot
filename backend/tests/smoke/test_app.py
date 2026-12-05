"""Plan 01 FastAPI application smoke tests."""

import importlib
import socket
from collections.abc import Callable
from types import ModuleType

import pytest
from _pytest.monkeypatch import MonkeyPatch
from backend.app.common.config import Settings
from backend.app.main import create_app
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


@pytest.mark.plan01
def test_importing_main_does_not_open_network_connections(
    monkeypatch: MonkeyPatch,
) -> None:
    def reject_connection(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("module import attempted a network connection")

    monkeypatch.setattr(socket, "create_connection", reject_connection)
    module: ModuleType = importlib.import_module("backend.app.main")
    reloaded_module = importlib.reload(module)
    factory: Callable[[Settings | None], FastAPI] = reloaded_module.create_app

    assert callable(factory)


@pytest.mark.plan01
def test_application_factory_returns_isolated_instances(settings: Settings) -> None:
    first_app = create_app(settings)
    second_app = create_app(settings)

    assert first_app is not second_app
    assert first_app.state.settings is settings
    assert second_app.state.settings is settings


@pytest.mark.plan01
@pytest.mark.asyncio
async def test_live_docs_and_openapi_routes_are_available(settings: Settings) -> None:
    app = create_app(settings)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        live_response = await client.get("/api/v1/health/live")
        docs_response = await client.get("/api/docs")
        openapi_response = await client.get("/api/openapi.json")

    assert live_response.status_code == 200
    assert live_response.json() == {"status": "ok"}
    assert docs_response.status_code == 200
    assert "text/html" in docs_response.headers["content-type"]
    assert openapi_response.status_code == 200
    openapi_paths = openapi_response.json()["paths"]
    assert "/api/v1/health/live" in openapi_paths
    assert "/api/v1/conversations/{conversation_id}/turns" in openapi_paths
    assert "/api/v1/conversations/{conversation_id}/turns/{turn_id}" in openapi_paths
    assert "post" not in openapi_paths["/api/v1/conversations/{conversation_id}/messages"]
    assert "/api/v1/conversations/{conversation_id}/events" not in openapi_paths


@pytest.mark.plan01
@pytest.mark.asyncio
async def test_unknown_api_route_returns_json_not_spa_html(settings: Settings) -> None:
    app = create_app(settings)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/not-found")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["error"]["code"] == "route_not_found"
    assert body["error"]["message"] == "API route not found."
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]
