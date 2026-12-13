"""Technical analysis endpoint over stored daily bars.

``last_close`` in the snapshot is the close of the last stored daily bar
(end-of-day, potentially delayed data) -- it is never a live price.  This
endpoint is read-only: it does not sync data or call any provider.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas.analysis import TechnicalAnalysisSnapshotRead
from app.services.analysis import (
    AnalysisInstrumentNotFoundError,
    AnalysisValidationError,
    TechnicalAnalysisService,
)

router = APIRouter(prefix="/instruments", tags=["analysis"])


@router.get("/{instrument_id}/analysis", response_model=TechnicalAnalysisSnapshotRead)
def get_analysis(
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> TechnicalAnalysisSnapshotRead:
    """Return the deterministic snapshot from stored ``1d`` bars."""
    try:
        return TechnicalAnalysisService().snapshot_for_instrument(db, instrument_id)
    except AnalysisInstrumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except AnalysisValidationError as exc:
        # Stored-data integrity failure (unreachable via the normal sync
        # path); never emit a snapshot from invalid bars.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
