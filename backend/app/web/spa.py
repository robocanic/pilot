"""Production SPA and API namespace fallback routing."""

from pathlib import Path, PurePosixPath

from backend.app.api.errors import ErrorEnvelopeRoute
from backend.app.common.errors import AppError
from fastapi import APIRouter, FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

_API_METHODS = (
    "GET",
    "HEAD",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "OPTIONS",
    "TRACE",
)


class SPAStaticFiles(StaticFiles):
    """Serve exact static files and fall back to the SPA for frontend routes."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory=directory, html=False, check_dir=False)

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or _is_static_asset_path(path):
                raise
        return await super().get_response("index.html", scope)


def configure_spa(app: FastAPI, *, distribution_directory: Path) -> None:
    """Register the API namespace fallback before the catch-all SPA mount."""
    app.include_router(_build_api_namespace_fallback_router())
    app.mount(
        "/",
        SPAStaticFiles(distribution_directory),
        name="spa",
    )


def _build_api_namespace_fallback_router() -> APIRouter:
    router = APIRouter(
        prefix="/api",
        route_class=ErrorEnvelopeRoute,
    )

    @router.api_route(
        "",
        methods=list(_API_METHODS),
        include_in_schema=False,
    )
    @router.api_route(
        "/{unmatched_path:path}",
        methods=list(_API_METHODS),
        include_in_schema=False,
    )
    async def unmatched_api_route(unmatched_path: str = "") -> None:
        del unmatched_path
        raise AppError(
            code="route_not_found",
            message="API route not found.",
            http_status=404,
        )

    return router


def _is_static_asset_path(path: str) -> bool:
    normalized = path.lstrip("/")
    return normalized == "assets" or normalized.startswith("assets/") or bool(
        PurePosixPath(normalized).suffix
    )
