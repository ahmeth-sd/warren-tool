"""Read-only chart-data endpoint over stored OHLCV bars.

Returns aligned per-bar indicator series and support/resistance zones for one
instrument/timeframe.  Indicators are computed over the full stored history
and then sliced to the newest ``limit`` bars.  This endpoint never syncs data
or calls a market-data provider, so a chart request cannot trigger network
access or mutation.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas.chart import ChartDataSnapshotRead
from app.providers.base import Timeframe
from app.services.analysis import (
    AnalysisInstrumentNotFoundError,
    AnalysisValidationError,
    TechnicalAnalysisService,
)

router = APIRouter(prefix="/instruments", tags=["chart"])


@router.get("/{instrument_id}/chart-data", response_model=ChartDataSnapshotRead)
def get_chart_data(
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
    timeframe: Timeframe = "1d",
    limit: int = Query(default=500, ge=1, le=5000),
) -> ChartDataSnapshotRead:
    """Return aligned chart series and zones for the stored history."""
    try:
        return TechnicalAnalysisService().chart_data_for_instrument(
            db,
            instrument_id,
            timeframe,
            limit,
        )
    except AnalysisInstrumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except AnalysisValidationError as exc:
        # Stored-data integrity failure (unreachable via the normal sync
        # path); never emit series from invalid bars.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
