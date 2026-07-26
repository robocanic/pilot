"""Public production web application surface."""

from backend.app.web.spa import SPAStaticFiles, configure_spa

__all__ = [
    "SPAStaticFiles",
    "configure_spa",
]
