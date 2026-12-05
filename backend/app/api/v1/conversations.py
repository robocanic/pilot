"""Tenant-isolated Conversation, Turn, and batch step-message HTTP endpoints."""

from __future__ import annotations

from http import HTTPStatus
from typing import Annotated

from backend.app.api.dependencies import (
    get_conversation_service,
    get_current_user,
    get_message_submission_service,
    require_authenticated_write,
)
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.common.errors import AppError
from backend.app.db import UserRecord
from backend.app.schemas.common import (
    MAX_TURN_PAGE_SIZE,
    CursorPageQuery,
    EntityId,
    InvalidCursorError,
    TurnPageQuery,
    decode_conversation_cursor,
    decode_turn_cursor,
    encode_conversation_cursor,
    encode_turn_cursor,
)
from backend.app.schemas.conversation import (
    ConversationListResponse,
    ConversationResponse,
    ConversationSubmitRequest,
    ConversationSummary,
    ConversationUpdate,
)
from backend.app.schemas.turn import (
    TurnError,
    TurnListResponse,
    TurnMessagesResponse,
    TurnResponse,
    TurnStepMessageResponse,
    TurnSubmissionResponse,
    TurnUsageResponse,
    TurnUserMessageResponse,
)
from backend.app.services.conversations import ConversationService, TurnDetailRecord
from backend.app.services.message_submission import MessageSubmissionService
from fastapi import APIRouter, Depends, Path, Query, Response, status

ConversationIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]
TurnIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]
ConversationPageParams = Annotated[CursorPageQuery, Query()]
TurnPageParams = Annotated[TurnPageQuery, Query()]


def build_conversations_router() -> APIRouter:
    router = APIRouter(route_class=ErrorEnvelopeRoute)

    @router.get(
        "/conversations",
        response_model=ConversationListResponse,
        tags=["conversations"],
    )
    async def list_conversations(
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
        page_query: ConversationPageParams,
    ) -> ConversationListResponse:
        database_cursor = None
        if page_query.cursor is not None:
            try:
                database_cursor = decode_conversation_cursor(page_query.cursor)
            except InvalidCursorError as exc:
                raise _invalid_cursor() from exc
        page = await service.list(
            user_id=user.id,
            cursor=database_cursor,
            limit=page_query.limit,
        )
        return ConversationListResponse(
            items=tuple(ConversationSummary.from_record(item) for item in page.items),
            next_cursor=(
                encode_conversation_cursor(page.next_cursor)
                if page.next_cursor is not None
                else None
            ),
        )

    @router.post(
        "/conversations",
        response_model=TurnSubmissionResponse,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["conversations"],
    )
    async def submit_conversation_turn(
        body: ConversationSubmitRequest,
        _: Annotated[None, Depends(require_authenticated_write)],
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[
            MessageSubmissionService,
            Depends(get_message_submission_service),
        ],
    ) -> TurnSubmissionResponse:
        result = await service.submit(
            user_id=user.id,
            conversation_id=(
                int(body.conversation_id)
                if body.conversation_id is not None
                else None
            ),
            content=body.content,
            client_message_id=body.client_message_id,
            title=body.title,
        )
        return TurnSubmissionResponse(
            conversation=ConversationResponse.from_record(
                result.conversation,
                active_turn_id=result.active_turn_id,
            ),
            turn=turn_response_from_detail(
                TurnDetailRecord(
                    turn=result.turn,
                    user_message=result.user_message,
                    final_message=result.final_message,
                )
            ),
        )

    @router.get(
        "/conversations/{conversation_id}",
        response_model=ConversationResponse,
        tags=["conversations"],
    )
    async def get_conversation(
        conversation_id: ConversationIdPath,
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
    ) -> ConversationResponse:
        detail = await service.get_with_active_turn(
            user_id=user.id,
            conversation_id=int(conversation_id),
        )
        return ConversationResponse.from_record(
            detail.conversation,
            active_turn_id=detail.active_turn_id,
        )

    @router.patch(
        "/conversations/{conversation_id}",
        response_model=ConversationResponse,
        tags=["conversations"],
    )
    async def update_conversation(
        conversation_id: ConversationIdPath,
        body: ConversationUpdate,
        _: Annotated[None, Depends(require_authenticated_write)],
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
    ) -> ConversationResponse:
        detail = await service.update_title(
            user_id=user.id,
            conversation_id=int(conversation_id),
            title=body.title,
        )
        return ConversationResponse.from_record(
            detail.conversation,
            active_turn_id=detail.active_turn_id,
        )

    @router.delete(
        "/conversations/{conversation_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["conversations"],
    )
    async def delete_conversation(
        conversation_id: ConversationIdPath,
        _: Annotated[None, Depends(require_authenticated_write)],
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
    ) -> Response:
        await service.delete(
            user_id=user.id,
            conversation_id=int(conversation_id),
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get(
        "/conversations/{conversation_id}/turns",
        response_model=TurnListResponse,
        tags=["turns"],
    )
    async def list_turns(
        conversation_id: ConversationIdPath,
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
        page_query: TurnPageParams,
    ) -> TurnListResponse:
        before_turn_no: int | None = None
        if page_query.cursor is not None:
            try:
                before_turn_no = decode_turn_cursor(page_query.cursor)
            except InvalidCursorError as exc:
                raise _invalid_cursor() from exc
        page = await service.list_active_turns_page(
            user_id=user.id,
            conversation_id=int(conversation_id),
            before_turn_no=before_turn_no,
            limit=page_query.limit,
        )
        return TurnListResponse(
            items=tuple(turn_response_from_detail(item) for item in page.items),
            next_cursor=(
                encode_turn_cursor(page.next_before_turn_no)
                if page.next_before_turn_no is not None
                else None
            ),
            active_turn_id=(
                str(page.active_turn_id) if page.active_turn_id is not None else None
            ),
        )

    @router.get(
        "/conversations/{conversation_id}/turns/{turn_id}",
        response_model=TurnResponse,
        tags=["turns"],
    )
    async def get_turn(
        conversation_id: ConversationIdPath,
        turn_id: TurnIdPath,
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
    ) -> TurnResponse:
        detail = await service.get_turn_detail(
            user_id=user.id,
            conversation_id=int(conversation_id),
            turn_id=int(turn_id),
        )
        return turn_response_from_detail(detail)

    @router.get(
        "/conversations/{conversation_id}/messages",
        response_model=TurnMessagesResponse,
        tags=["messages"],
    )
    async def list_turn_step_messages(
        conversation_id: ConversationIdPath,
        turn_id: Annotated[
            list[EntityId],
            Query(min_length=1, max_length=MAX_TURN_PAGE_SIZE),
        ],
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
    ) -> TurnMessagesResponse:
        unique_turn_ids = tuple(dict.fromkeys(int(item) for item in turn_id))
        records = await service.list_step_messages_for_turns(
            user_id=user.id,
            conversation_id=int(conversation_id),
            turn_ids=unique_turn_ids,
        )
        return TurnMessagesResponse(
            items=tuple(
                TurnStepMessageResponse.from_record(record) for record in records
            )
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


def turn_response_from_detail(detail: TurnDetailRecord) -> TurnResponse:
    record = detail.turn
    error = (
        TurnError(code=record.error_code, message=record.error_message)
        if record.error_code is not None and record.error_message is not None
        else None
    )
    usage = (
        TurnUsageResponse.from_domain(record.usage)
        if record.usage is not None
        else None
    )
    return TurnResponse(
        id=str(record.id),
        conversation_id=str(record.conversation_id),
        turn_no=str(record.turn_no),
        parent_turn_id=(
            str(record.parent_turn_id) if record.parent_turn_id is not None else None
        ),
        request_message_id=str(record.request_message_id),
        attempt_no=record.attempt_no,
        is_active=record.is_active,
        turn_status=record.turn_status,
        final_message_id=(
            str(record.final_message_id)
            if record.final_message_id is not None
            else None
        ),
        provider=record.provider,
        model=record.model,
        model_calls=record.model_calls,
        tool_calls=record.tool_calls,
        usage=usage,
        error=error,
        events_url=f"/api/v1/conversations/{record.conversation_id}/turns/{record.id}/events",
        started_at=record.started_at,
        first_token_at=record.first_token_at,
        finished_at=record.finished_at,
        user_message=TurnUserMessageResponse.from_record(detail.user_message),
        final_message=(
            TurnStepMessageResponse.from_record(detail.final_message)
            if detail.final_message is not None
            else None
        ),
    )


def _invalid_cursor() -> AppError:
    return AppError(
        code="invalid_cursor",
        message="The pagination cursor is invalid.",
        http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
    )
