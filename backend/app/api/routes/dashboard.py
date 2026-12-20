"""Dashboard bulk endpoint and sync operations."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas.dashboard import (
    BulkSyncItemResult,
    BulkSyncRequest,
    BulkSyncResponse,
    DashboardResponse,
)
from app.core.time import utc_now_naive
from app.db.models import Instrument, WatchlistItem
from app.services.dashboard import build_dashboard
from app.services.sync import MarketDataSyncService, SyncError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardResponse)
def get_dashboard(db: Annotated[Session, Depends(get_db)]) -> DashboardResponse:
    """Return the complete market dashboard with all watchlist instruments.

    Read-only: never calls a market-data provider or the AI provider and
    executes a constant number of database queries regardless of watchlist size.
    """
    data = build_dashboard(db)
    return DashboardResponse(**data)


@router.post("/sync", response_model=BulkSyncResponse)
def bulk_sync_watchlist(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    body: BulkSyncRequest,
) -> BulkSyncResponse:
    """Sync several/watchlist instruments sequentially with isolated results.

    Each instrument runs through the existing single-instrument sync service
    (including its cache/guard/mapping checks).  A failure is recorded per item
    and never aborts the remaining instruments; provider calls are never made
    concurrently.
    """
    sync_service: MarketDataSyncService = request.app.state.sync_service
    timeframe = body.timeframe
    started_at = utc_now_naive()

    if body.instrument_ids is not None:
        # Deduplicate while preserving caller order.
        instrument_ids = list(dict.fromkeys(body.instrument_ids))
    else:
        instrument_ids = list(
            db.scalars(
                select(WatchlistItem.instrument_id).order_by(
                    WatchlistItem.sort_order, WatchlistItem.id
                )
            ).all()
        )

    symbols = {
        instrument.id: instrument.symbol
        for instrument in db.scalars(
            select(Instrument).where(Instrument.id.in_(instrument_ids))
        ).all()
    }

    results: list[BulkSyncItemResult] = []
    for instrument_id in instrument_ids:
        symbol = symbols.get(instrument_id, f"id:{instrument_id}")
        try:
            result = sync_service.sync(db, instrument_id, timeframe, refresh=True)
        except SyncError as exc:
            results.append(
                BulkSyncItemResult(
                    instrument_id=instrument_id,
                    symbol=symbol,
                    success=False,
                    timeframe=timeframe,
                    error=str(exc),
                )
            )
        except Exception:  # noqa: BLE001 - isolate unexpected per-item failures
            logger.exception("Unexpected bulk sync failure for instrument %s", instrument_id)
            db.rollback()
            results.append(
                BulkSyncItemResult(
                    instrument_id=instrument_id,
                    symbol=symbol,
                    success=False,
                    timeframe=timeframe,
                    error="Beklenmeyen bir veri senkronizasyonu hatası oluştu.",
                )
            )
        else:
            results.append(
                BulkSyncItemResult(
                    instrument_id=instrument_id,
                    symbol=symbol,
                    success=True,
                    timeframe=result.timeframe,
                    inserted=result.inserted,
                    updated=result.updated,
                    last_bar_date=result.last_bar_date,
                    last_bar_complete=result.last_bar_complete,
                    fetched_at=result.fetched_at,
                    data_delay_note=result.data_delay_note,
                    error=None,
                    cache_hit=result.cache_hit,
                )
            )

    completed_at = utc_now_naive()
    return BulkSyncResponse(
        timeframe=timeframe,
        results=results,
        started_at=started_at,
        completed_at=completed_at,
    )
