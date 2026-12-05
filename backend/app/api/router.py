"""Top-level API v1 router assembly."""

from backend.app.api.errors import (
    API_FALLBACK_METHODS,
    ErrorEnvelopeRoute,
    method_not_allowed,
    route_not_found,
)
from backend.app.api.v1 import (
    build_auth_router,
    build_conversations_router,
    build_system_router,
)
from fastapi import APIRouter
from fastapi.routing import APIRoute
from starlette.requests import Request

API_V1_PREFIX = "/api/v1"


def build_api_router(*, events_router: APIRouter | None = None) -> APIRouter:
    """Build the stable v1 JSON router consumed by the application factory."""
    router = APIRouter(
        prefix=API_V1_PREFIX,
        route_class=ErrorEnvelopeRoute,
    )
    base_routers = (
        build_auth_router(),
        build_system_router(),
        build_conversations_router(),
    )
    child_routers = (*base_routers, events_router) if events_router is not None else base_routers
    known_routes = tuple(
        route
        for child_router in child_routers
        for route in child_router.routes
        if isinstance(route, APIRoute)
    )
    for child_router in child_routers:
        router.include_router(child_router)

    @router.api_route(
        "/{unmatched_path:path}",
        methods=list(API_FALLBACK_METHODS),
        include_in_schema=False,
    )
    async def unmatched_api_v1_route(
        request: Request,
        unmatched_path: str,
    ) -> None:
        del unmatched_path
        matching_methods: set[str] = set()
        relative_path = request.url.path.removeprefix(API_V1_PREFIX)
        for route in known_routes:
            if route.path_regex.match(relative_path) is not None:
                matching_methods.update(route.methods or ())
        if matching_methods:
            raise method_not_allowed()
        raise route_not_found()

    return router


api_router = build_api_router()
