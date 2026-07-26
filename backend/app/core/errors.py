"""Infrastructure-neutral application errors."""

from http import HTTPStatus


class AppError(Exception):
    """Base error containing only a stable code and client-safe message."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        http_status: int | HTTPStatus | None = None,
    ) -> None:
        if not code.strip():
            raise ValueError("AppError code must not be empty")
        if not message.strip():
            raise ValueError("AppError message must not be empty")

        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = int(http_status) if http_status is not None else None
