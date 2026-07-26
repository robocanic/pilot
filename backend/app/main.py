"""FastAPI application assembly with no import-time external I/O."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from backend.app.api.router import api_router
from backend.app.core.config import Settings
from backend.app.core.logging import configure_logging, shutdown_logging
from fastapi import FastAPI


@asynccontextmanager
async def application_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Own application resources; later plans extend this seam during assembly."""
    try:
        yield
    finally:
        shutdown_logging(app.state.logging_listener)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a configured FastAPI application without connecting to external services."""
    resolved_settings = settings or Settings.load()
    logging_listener = configure_logging(resolved_settings.logging)

    app = FastAPI(
        title="Pilot",
        debug=resolved_settings.application.debug,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=application_lifespan,
    )
    app.state.settings = resolved_settings
    app.state.logging_listener = logging_listener
    app.include_router(api_router)
    return app
