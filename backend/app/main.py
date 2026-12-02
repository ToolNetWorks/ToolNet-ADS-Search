"""FastAPI composition root; application construction performs no I/O."""

from fastapi import FastAPI

from backend.app.api.error_handlers import register_error_handlers
from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging


def create_app() -> FastAPI:
    """Construct the API shell without connecting to databases or providers."""

    settings = get_settings()
    configure_logging()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
    )
    register_error_handlers(application)
    return application


app = create_app()
