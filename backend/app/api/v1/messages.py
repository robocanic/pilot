"""User Message submission endpoint."""

from __future__ import annotations

from http import HTTPStatus
from typing import Annotated

from backend.app.api.dependencies import (
    get_current_user,
    get_message_submission_service,
    require_authenticated_write,
)
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.api.v1.conversations import turn_response_from_record
from backend.app.db import UserRecord
from backend.app.schemas.common import EntityId
from backend.app.schemas.conversation import ConversationResponse
from backend.app.schemas.message import (
    MessageCreate,
    MessageResponse,
    MessageSubmissionResponse,
)
from backend.app.services.message_submission import MessageSubmissionService
from fastapi import APIRouter, Depends, Path, status

ConversationIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]


def build_messages_router() -> APIRouter:
    router = APIRouter(route_class=ErrorEnvelopeRoute)

    @router.post(
        "/conversations/{conversation_id}/messages",
        response_model=MessageSubmissionResponse,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["messages"],
    )
    async def submit_message(
        conversation_id: ConversationIdPath,
        body: MessageCreate,
        _: Annotated[None, Depends(require_authenticated_write)],
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[
            MessageSubmissionService,
            Depends(get_message_submission_service),
        ],
    ) -> MessageSubmissionResponse:
        result = await service.submit(
            user_id=user.id,
            conversation_id=int(conversation_id),
            content=body.content,
            client_message_id=body.client_message_id,
        )
        return MessageSubmissionResponse(
            conversation=ConversationResponse.from_record(result.conversation),
            user_message=MessageResponse.from_record(
                result.user_message,
                turn_id=result.user_message.turn_id,
            ),
            turn=turn_response_from_record(result.turn),
        )

    document_error_responses(
        router,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.CONFLICT,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
    return router
