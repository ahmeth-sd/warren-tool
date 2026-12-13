"""FastAPI application entrypoint and lifecycle wiring."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes.health import router as health_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    resolved_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger = configure_logging(
            level=resolved_settings.log_level,
            secrets=resolved_settings.get_secret_values(),
        )
        engine = create_db_engine(resolved_settings.database_url)
        session_factory = create_session_factory(engine)

        app.state.settings = resolved_settings
        app.state.db_engine = engine
        app.state.session_factory = session_factory

        logger.info("MarketScope AI backend started (env=%s)", resolved_settings.app_env)
        try:
            yield
        finally:
            engine.dispose()
            logger.info("MarketScope AI backend stopped")

    application = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.include_router(health_router, prefix="/api")
    return application


app = create_app()
