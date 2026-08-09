"""Independent resumable conversation events router."""

from http import HTTPStatus
from typing import Annotated, cast

from backend.app.api.dependencies import CurrentUserIdDependency
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.common.config import Settings
from backend.app.common.errors import AppError
from backend.app.schemas.common import EntityId
from backend.app.services import ConversationStreamingService, select_stream_cursor
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import StreamingResponse

ConversationIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]


def build_events_router(
    service: ConversationStreamingService,
    *,
    current_user_id_dependency: CurrentUserIdDependency | None = None,
    route_prefix: str = "/api/v1",
) -> APIRouter:
    """Build the router for later inclusion by the integration plan."""
    identity = current_user_id_dependency or _configured_development_user_id
    router = APIRouter(route_class=ErrorEnvelopeRoute)

    async def get_conversation_events(
        conversation_id: ConversationIdPath,
        user_id: Annotated[int, Depends(identity)],
        after: Annotated[str | None, Query()] = None,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    ) -> StreamingResponse:
        try:
            cursor = select_stream_cursor(after, last_event_id)
        except ValueError as exc:
            raise AppError(
                code="invalid_stream_cursor",
                message="The event stream cursor is invalid.",
                http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
            ) from exc
        state = await service.get_state(
            user_id=user_id,
            conversation_id=int(conversation_id),
        )
        if state is None:
            raise AppError(
                code="conversation_not_found",
                message="The conversation was not found.",
                http_status=HTTPStatus.NOT_FOUND,
            )
        return StreamingResponse(
            service.stream(state=state, cursor=cursor),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    router.add_api_route(
        f"{route_prefix}/conversations/{{conversation_id}}/events",
        get_conversation_events,
        methods=["GET"],
        response_class=StreamingResponse,
        tags=["conversations"],
        include_in_schema=False,
    )
    document_error_responses(
        router,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
    return router


async def _configured_development_user_id(request: Request) -> int:
    """Keep the P05 standalone builder usable until P11 injects P04 identity."""
    settings = cast(Settings, request.app.state.settings)
    user_id = settings.application.dev_user_id
    if user_id is None:
        raise AppError(
            code="current_user_unavailable",
            message="The configured development user is unavailable.",
            http_status=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    return user_id
