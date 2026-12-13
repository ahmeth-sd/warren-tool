"""Liveness and database readiness endpoints."""

import logging

from fastapi import APIRouter, Request, Response, status

from app.db.session import check_db_readiness

logger = logging.getLogger("marketscope.health")

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
def liveness(request: Request) -> dict[str, str]:
    """Return simple liveness status without hitting external dependencies."""
    settings = request.app.state.settings
    return {
        "status": "ok",
        "service": "marketscope-backend",
        "environment": settings.app_env,
    }


@router.get("/ready")
def readiness(request: Request, response: Response) -> dict[str, object]:
    """Verify database connectivity and required SQLite pragmas."""
    try:
        db_status = check_db_readiness(request.app.state.db_engine)
    except Exception:
        logger.exception("Database readiness check failed")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "not_ready",
            "detail": "Database readiness check failed",
        }

    return {
        "status": "ready",
        "database": db_status,
    }
