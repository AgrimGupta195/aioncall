"""FastAPI application entrypoint."""

from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.incidents import router as incidents_router
from app.core.config import get_settings
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="AI On-Call Engineer API",
    )
    app.include_router(auth_router)
    app.include_router(incidents_router)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok", "app": settings.app_name}

    return app


app = create_app()
