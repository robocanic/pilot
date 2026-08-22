"""Production SPA and API namespace routing matrix."""

from pathlib import Path

import pytest
from backend.app.common.config import Settings
from backend.app.main import create_app
from httpx import ASGITransport, AsyncClient

_SPA_MARKER = "pilot-spa-routing-marker"


def _settings_with_spa_directory(settings: Settings, directory: Path) -> Settings:
    web = settings.application.web.model_copy(
        update={"spa_dist_dir": directory},
    )
    application = settings.application.model_copy(
        update={"web": web},
    )
    return settings.model_copy(update={"application": application})


@pytest.fixture
def spa_distribution(tmp_path: Path) -> Path:
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text(
        f"<!doctype html><main>{_SPA_MARKER}</main>",
        encoding="utf-8",
    )
    (assets / "app-a1b2c3.js").write_text(
        "globalThis.pilotAssetLoaded = true;",
        encoding="utf-8",
    )
    return tmp_path


@pytest.mark.asyncio
async def test_spa_deep_link_and_exact_asset_routes(
    settings: Settings,
    spa_distribution: Path,
) -> None:
    app = create_app(_settings_with_spa_directory(settings, spa_distribution))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        root_response = await client.get("/")
        deep_link_response = await client.get("/c/123")
        asset_response = await client.get("/assets/app-a1b2c3.js")
        missing_asset_response = await client.get("/assets/missing.js")

    assert root_response.status_code == 200
    assert deep_link_response.status_code == 200
    assert root_response.text == deep_link_response.text
    assert _SPA_MARKER in root_response.text
    assert asset_response.status_code == 200
    assert asset_response.headers["content-type"].startswith("text/javascript")
    assert asset_response.text == "globalThis.pilotAssetLoaded = true;"
    assert missing_asset_response.status_code == 404
    assert _SPA_MARKER not in missing_asset_response.text


@pytest.mark.asyncio
async def test_api_routes_never_fall_back_to_spa(
    settings: Settings,
    spa_distribution: Path,
) -> None:
    app = create_app(_settings_with_spa_directory(settings, spa_distribution))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url=str(settings.application.base_url),
        headers={"Origin": str(settings.application.base_url).rstrip("/")},
    ) as client:
        live_response = await client.get("/api/v1/health/live")
        api_root_response = await client.get("/api")
        unknown_response = await client.get("/api/does-not-exist")
        unknown_post_response = await client.post("/api/does-not-exist")
        unknown_trace_response = await client.request(
            "TRACE",
            "/api/does-not-exist",
        )
        versioned_unknown_response = await client.get("/api/v1/does-not-exist")
        known_post_response = await client.post("/api/v1/health/live")
        known_options_response = await client.options("/api/v1/health/live")
        docs_response = await client.get("/api/docs")
        oauth_redirect_response = await client.get("/api/docs/oauth2-redirect")
        openapi_response = await client.get("/api/openapi.json")

    assert live_response.status_code == 200
    assert live_response.json() == {"status": "ok"}
    for response in (
        api_root_response,
        unknown_response,
        unknown_post_response,
        unknown_trace_response,
        versioned_unknown_response,
    ):
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["error"]["code"] == "route_not_found"
        assert _SPA_MARKER not in response.text
    for response in (known_post_response, known_options_response):
        assert response.status_code == 405
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["error"]["code"] == "method_not_allowed"
        assert _SPA_MARKER not in response.text
    assert docs_response.status_code == 200
    assert docs_response.headers["content-type"].startswith("text/html")
    assert oauth_redirect_response.status_code == 200
    assert oauth_redirect_response.headers["content-type"].startswith("text/html")
    assert openapi_response.status_code == 200
    assert openapi_response.headers["content-type"].startswith("application/json")
    assert "/api/v1/health/live" in openapi_response.json()["paths"]
