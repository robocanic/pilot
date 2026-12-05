"""Registration, login, and logout HTTP adapter."""

from __future__ import annotations

from http import HTTPStatus
from typing import Annotated, NoReturn

from backend.app.api.dependencies import (
    get_authentication_service,
    get_token_codec,
)
from backend.app.api.errors import (
    ErrorEnvelopeRoute,
    auth_service_unavailable,
    document_error_responses,
    request_validation_failed,
)
from backend.app.api.security import (
    clear_session_cookie,
    get_settings,
    read_session_token,
    set_session_cookie,
    verify_csrf_header,
)
from backend.app.auth import BaseTokenCodec, SessionToken
from backend.app.auth.models import (
    AuthServiceUnavailable,
    EmailNormalizationError,
    PasswordPolicyViolation,
    SessionTokenInvalid,
)
from backend.app.common.config import Settings
from backend.app.common.errors import AppError
from backend.app.schemas.auth import (
    AuthenticatedBootstrapResponse,
    LoginRequest,
    RegisterRequest,
)
from backend.app.services.authentication import (
    AuthenticatedSession,
    AuthenticationRequired,
    AuthenticationService,
    DisplayNameInvalid,
    InvalidCredentials,
    RegistrationEmailUnavailable,
)
from fastapi import APIRouter, Depends, Request, Response, status


def build_auth_router() -> APIRouter:
    router = APIRouter(prefix="/auth", route_class=ErrorEnvelopeRoute)

    @router.post(
        "/register",
        response_model=AuthenticatedBootstrapResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["authentication"],
    )
    async def register(
        body: RegisterRequest,
        request: Request,
        response: Response,
        service: Annotated[AuthenticationService, Depends(get_authentication_service)],
        codec: Annotated[BaseTokenCodec, Depends(get_token_codec)],
    ) -> AuthenticatedBootstrapResponse:
        settings = get_settings(request)
        try:
            result = await service.register(
                email=body.email,
                display_name=body.display_name,
                password=body.password,
                old_token=_optional_old_token(request, codec),
            )
        except BaseException as error:
            _raise_public_auth_error(error)
        set_session_cookie(response, result.token, settings)
        return _response(result, settings)

    @router.post(
        "/login",
        response_model=AuthenticatedBootstrapResponse,
        tags=["authentication"],
    )
    async def login(
        body: LoginRequest,
        request: Request,
        response: Response,
        service: Annotated[AuthenticationService, Depends(get_authentication_service)],
        codec: Annotated[BaseTokenCodec, Depends(get_token_codec)],
    ) -> AuthenticatedBootstrapResponse:
        settings = get_settings(request)
        try:
            result = await service.login(
                email=body.email,
                password=body.password,
                old_token=_optional_old_token(request, codec),
            )
        except BaseException as error:
            _raise_public_auth_error(error)
        set_session_cookie(response, result.token, settings)
        return _response(result, settings)

    @router.post(
        "/logout",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["authentication"],
    )
    async def logout(
        request: Request,
        service: Annotated[AuthenticationService, Depends(get_authentication_service)],
        codec: Annotated[BaseTokenCodec, Depends(get_token_codec)],
    ) -> Response:
        settings = get_settings(request)
        body = await request.body()
        if body or request.headers.getlist("content-type"):
            raise request_validation_failed()
        token = _optional_old_token(request, codec)
        if token is None:
            return _cleared_no_content_response(settings)
        try:
            authenticated = await service.authenticate_passive(token)
        except AuthenticationRequired:
            return _cleared_no_content_response(settings)
        except AuthServiceUnavailable as error:
            _raise_public_auth_error(error)
        verify_csrf_header(request, token=authenticated.token, token_codec=codec)
        try:
            await service.logout(authenticated.token)
        except AuthServiceUnavailable as error:
            _raise_public_auth_error(error)
        return _cleared_no_content_response(settings)

    document_error_responses(
        router,
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.CONFLICT,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
    return router


def _optional_old_token(request: Request, codec: BaseTokenCodec) -> SessionToken | None:
    try:
        return read_session_token(request, token_codec=codec)
    except SessionTokenInvalid:
        return None


def _cleared_no_content_response(settings: Settings) -> Response:
    response = Response(status_code=HTTPStatus.NO_CONTENT)
    clear_session_cookie(response, settings)
    return response


def _response(
    result: AuthenticatedSession,
    settings: Settings,
) -> AuthenticatedBootstrapResponse:
    return AuthenticatedBootstrapResponse.from_parts(
        user=result.user,
        csrf_token=result.csrf_token.reveal(),
        max_message_length=settings.agent.messages.max_message_length,
    )


def _raise_public_auth_error(error: BaseException) -> NoReturn:
    if isinstance(error, InvalidCredentials):
        public = AppError(
            code="invalid_credentials",
            message="The email or password is invalid.",
            http_status=HTTPStatus.UNAUTHORIZED,
        )
    elif isinstance(error, RegistrationEmailUnavailable):
        public = AppError(
            code="email_unavailable",
            message="This email address is unavailable.",
            http_status=HTTPStatus.CONFLICT,
        )
    elif isinstance(error, AuthServiceUnavailable):
        public = auth_service_unavailable()
    elif isinstance(
        error,
        (EmailNormalizationError, PasswordPolicyViolation, DisplayNameInvalid),
    ):
        public = request_validation_failed()
    else:
        raise error
    raise public from error
