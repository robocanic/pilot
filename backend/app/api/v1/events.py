"""Independent resumable conversation events router."""

from typing import Annotated, cast

from backend.app.core.config import Settings
from backend.app.services import ConversationStreamingService, select_stream_cursor
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse


def build_events_router(service: ConversationStreamingService) -> APIRouter:
    """Build the router for later inclusion by the integration plan."""
    router = APIRouter()

    async def get_conversation_events(
        conversation_id: int,
        request: Request,
        after: Annotated[str | None, Query()] = None,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    ) -> StreamingResponse:
        settings = cast(Settings, request.app.state.settings)
        user_id = settings.application.dev_user_id
        if user_id is None:
            raise HTTPException(status_code=401, detail="identity unavailable")
        try:
            cursor = select_stream_cursor(after, last_event_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid Redis Stream cursor") from exc
        state = await service.get_state(user_id=user_id, conversation_id=conversation_id)
        if state is None:
            raise HTTPException(status_code=404, detail="conversation not found")
        return StreamingResponse(
            service.stream(state=state, cursor=cursor),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    router.add_api_route(
        "/api/v1/conversations/{conversation_id}/events",
        get_conversation_events,
        methods=["GET"],
        response_class=StreamingResponse,
        tags=["conversations"],
    )
    return router
