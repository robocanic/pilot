"""Tenant-isolated Conversation CRUD and history endpoints."""

from __future__ import annotations

from http import HTTPStatus
from typing import Annotated

from backend.app.api.dependencies import (
    get_conversation_service,
    get_current_user,
    require_authenticated_write,
)
from backend.app.api.errors import ErrorEnvelopeRoute, document_error_responses
from backend.app.common.errors import AppError
from backend.app.db import UserRecord
from backend.app.schemas.common import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    EntityId,
    InvalidCursorError,
    decode_conversation_cursor,
    decode_message_cursor,
    encode_conversation_cursor,
    encode_message_cursor,
)
from backend.app.schemas.conversation import (
    ConversationCreate,
    ConversationListResponse,
    ConversationResponse,
    ConversationSummary,
    ConversationUpdate,
)
from backend.app.schemas.message import MessageListResponse, MessageResponse
from backend.app.services.conversations import ConversationService
from fastapi import APIRouter, Depends, Path, Query, Response, status

ConversationIdPath = Annotated[
    EntityId,
    Path(pattern=r"^[1-9][0-9]*$", max_length=20),
]
PageLimit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]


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
        cursor: Annotated[str | None, Query(max_length=1024)] = None,
        limit: PageLimit = DEFAULT_PAGE_SIZE,
    ) -> ConversationListResponse:
        database_cursor = None
        if cursor is not None:
            try:
                database_cursor = decode_conversation_cursor(cursor)
            except InvalidCursorError as exc:
                raise _invalid_cursor() from exc
        page = await service.list(
            user_id=user.id,
            cursor=database_cursor,
            limit=limit,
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
        response_model=ConversationResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["conversations"],
    )
    async def create_conversation(
        body: ConversationCreate,
        _: Annotated[None, Depends(require_authenticated_write)],
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
    ) -> ConversationResponse:
        record = await service.create(user_id=user.id, title=body.title)
        return ConversationResponse.from_record(record)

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
        record = await service.get(
            user_id=user.id,
            conversation_id=int(conversation_id),
        )
        return ConversationResponse.from_record(record)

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
        record = await service.update_title(
            user_id=user.id,
            conversation_id=int(conversation_id),
            title=body.title,
        )
        return ConversationResponse.from_record(record)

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
        "/conversations/{conversation_id}/messages",
        response_model=MessageListResponse,
        tags=["messages"],
    )
    async def list_messages(
        conversation_id: ConversationIdPath,
        user: Annotated[UserRecord, Depends(get_current_user)],
        service: Annotated[ConversationService, Depends(get_conversation_service)],
        cursor: Annotated[str | None, Query(max_length=1024)] = None,
        limit: PageLimit = DEFAULT_PAGE_SIZE,
    ) -> MessageListResponse:
        sequence_cursor = None
        if cursor is not None:
            try:
                sequence_cursor = decode_message_cursor(cursor)
            except InvalidCursorError as exc:
                raise _invalid_cursor() from exc
        page = await service.list_messages(
            user_id=user.id,
            conversation_id=int(conversation_id),
            sequence_cursor=sequence_cursor,
            limit=limit,
        )
        return MessageListResponse(
            items=tuple(MessageResponse.from_record(item) for item in page.items),
            next_cursor=(
                encode_message_cursor(page.next_sequence_no)
                if page.next_sequence_no is not None
                else None
            ),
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


def _invalid_cursor() -> AppError:
    return AppError(
        code="invalid_cursor",
        message="The pagination cursor is invalid.",
        http_status=HTTPStatus.UNPROCESSABLE_ENTITY,
    )
