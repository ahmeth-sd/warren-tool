"""FastAPI application entrypoint and lifecycle wiring."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI

from app.ai.providers.base import LLMProvider
from app.ai.providers.gemini import GeminiProvider
from app.api.routes.ai_reports import router as ai_reports_router
from app.api.routes.analysis import router as analysis_router
from app.api.routes.backup import router as backup_router
from app.api.routes.chart import router as chart_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.health import router as health_router
from app.api.routes.instruments import router as instruments_router
from app.api.routes.investor import router as investor_router
from app.api.routes.portfolio import router as portfolio_router
from app.api.routes.portfolio_reviews import router as portfolio_reviews_router
from app.api.routes.watchlist import router as watchlist_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory
from app.providers import create_market_data_provider
from app.providers.base import MarketDataProvider
from app.services.ai_reports import AIReportService
from app.services.auto_sync import AutoSyncService
from app.services.portfolio_reviews import PortfolioReviewService
from app.services.sync import MarketDataSyncService


def create_app(
    settings: Settings | None = None,
    market_data_provider: MarketDataProvider | None = None,
    llm_provider: LLMProvider | None = None,
) -> FastAPI:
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
        provider = market_data_provider or create_market_data_provider()
        sync_service = MarketDataSyncService(
            provider,
            ttl=timedelta(hours=resolved_settings.market_data_cache_ttl_hours),
        )
        ai_provider = llm_provider or GeminiProvider(
            api_key=(
                resolved_settings.gemini_api_key.get_secret_value()
                if resolved_settings.gemini_api_key is not None
                else None
            ),
            model=resolved_settings.gemini_model,
            timeout_seconds=resolved_settings.gemini_timeout_seconds,
            thinking_level=resolved_settings.gemini_thinking_level,
            max_output_tokens=resolved_settings.gemini_max_output_tokens,
        )

        app.state.settings = resolved_settings
        app.state.db_engine = engine
        app.state.session_factory = session_factory
        app.state.market_data_provider = provider
        app.state.sync_service = sync_service
        app.state.llm_provider = ai_provider
        app.state.ai_report_service = AIReportService(ai_provider)
        app.state.portfolio_review_service = PortfolioReviewService(ai_provider)
        auto_sync_service = AutoSyncService(
            session_factory,
            sync_service,
            interval_seconds=resolved_settings.auto_sync_interval_seconds,
            logger=logger,
        )
        app.state.auto_sync_service = auto_sync_service

        logger.info("MarketScope AI backend started (env=%s)", resolved_settings.app_env)
        if resolved_settings.auto_sync_enabled:
            auto_sync_service.start()
            logger.info(
                "Auto market data sync started interval_seconds=%s",
                resolved_settings.auto_sync_interval_seconds,
            )
        try:
            yield
        finally:
            auto_sync_service.stop()
            engine.dispose()
            logger.info("MarketScope AI backend stopped")

    application = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.include_router(health_router, prefix="/api")
    application.include_router(instruments_router, prefix="/api")
    application.include_router(analysis_router, prefix="/api")
    application.include_router(chart_router, prefix="/api")
    application.include_router(ai_reports_router, prefix="/api")
    application.include_router(backup_router, prefix="/api")
    application.include_router(watchlist_router, prefix="/api")
    application.include_router(dashboard_router, prefix="/api")
    application.include_router(portfolio_router, prefix="/api")
    application.include_router(portfolio_reviews_router, prefix="/api")
    application.include_router(investor_router, prefix="/api")
    return application


app = create_app()
