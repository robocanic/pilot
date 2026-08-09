"""Plan 01 infrastructure-neutral error tests."""

from http import HTTPStatus

import pytest
from backend.app.common.errors import AppError


@pytest.mark.plan01
def test_app_error_exposes_stable_safe_fields() -> None:
    error = AppError(
        code="configuration_invalid",
        message="The application configuration is invalid.",
        http_status=HTTPStatus.INTERNAL_SERVER_ERROR,
    )

    assert error.code == "configuration_invalid"
    assert error.message == "The application configuration is invalid."
    assert error.http_status == 500
    assert str(error) == error.message


@pytest.mark.plan01
@pytest.mark.parametrize(("code", "message"), [("", "safe"), ("stable", "")])
def test_app_error_rejects_empty_fields(code: str, message: str) -> None:
    with pytest.raises(ValueError):
        AppError(code=code, message=message)
