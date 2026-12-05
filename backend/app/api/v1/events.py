"""Independent resumable conversation events router."""

from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Annotated, cast

from backend.app.api.dependencies import (
    CurrentSessionDependency,
    get_authenticated_session,
)
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.auth.models import AuthServiceUnavailable
from backend.app.common.errors import AppError
from backend.app.schemas.common import EntityId
from backend.app.services import ConversationStreamingService, select_stream_cursor
from backend.app.services.authentication import (
    AuthenticatedSession,
    AuthenticationRequired,
    AuthenticationService,
)
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import StreamingResponse

ConversationIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]
TurnIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]


def build_events_router(
    service: ConversationStreamingService,
    *,
    current_session_dependency: CurrentSessionDependency | None = None,
    route_prefix: str = "/api/v1",
) -> APIRouter:
    """Build the per-turn resumable SSE events router."""
    identity = current_session_dependency or get_authenticated_session
    router = APIRouter(route_class=ErrorEnvelopeRoute)

    async def get_turn_events(
        conversation_id: ConversationIdPath,
        turn_id: TurnIdPath,
        request: Request,
        authenticated: Annotated[AuthenticatedSession | int, Depends(identity)],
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
        user_id = (
            authenticated.user.id
            if isinstance(authenticated, AuthenticatedSession)
            else authenticated
        )
        state = await service.get_state(
            user_id=user_id,
            conversation_id=int(conversation_id),
            turn_id=int(turn_id),
        )
        if state is None:
            raise AppError(
                code="turn_not_found",
                message="The turn was not found.",
                http_status=HTTPStatus.NOT_FOUND,
            )
        validator: Callable[[], Awaitable[bool]] | None = None
        if isinstance(authenticated, AuthenticatedSession):
            auth_service = cast(
                AuthenticationService,
                request.app.state.authentication_service,
            )

            async def passive_session_is_valid() -> bool:
                try:
                    await auth_service.authenticate_passive(authenticated.token)
                except (AuthenticationRequired, AuthServiceUnavailable):
                    return False
                return True

            validator = passive_session_is_valid
        return StreamingResponse(
            service.stream(
                state=state,
                cursor=cursor,
                passive_session_is_valid=validator,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    router.add_api_route(
        f"{route_prefix}/conversations/{{conversation_id}}/turns/{{turn_id}}/events",
        get_turn_events,
        methods=["GET"],
        response_class=StreamingResponse,
        tags=["turns"],
        include_in_schema=False,
    )
    document_error_responses(
        router,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
    return router
