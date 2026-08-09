"""Production wiring must never register browser-test control routes."""

from backend.app.common.config import Settings
from backend.app.main import create_app


def test_production_app_has_no_e2e_control_route(settings: Settings) -> None:
    application = create_app(settings)

    registered_paths = {
        path
        for route in application.routes
        if isinstance((path := getattr(route, "path", None)), str)
    }

    assert not any(path.startswith("/_test") for path in registered_paths)
