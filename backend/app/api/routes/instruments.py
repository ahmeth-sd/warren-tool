"""Instrument listing, OHLCV access, sync, and mapping verification endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_db
from app.api.schemas.instruments import (
    BarsResponse,
    InstrumentRead,
    MappingVerificationRead,
    OHLCVBarRead,
    ProviderMappingRead,
    SyncResultRead,
    SyncStateRead,
)
from app.db.models import Instrument, InstrumentProviderMapping, OHLCVBar, SyncState
from app.providers.base import Timeframe
from app.services.instruments import MappingNotFoundError, verify_mapping
from app.services.sync import (
    SyncError,
    SyncInProgressError,
    SyncInstrumentInactiveError,
    SyncInstrumentNotFoundError,
    SyncMappingNotVerifiedError,
    SyncProviderError,
    SyncValidationError,
)

router = APIRouter(prefix="/instruments", tags=["instruments"])


@router.get("", response_model=list[InstrumentRead])
def list_instruments(db: Annotated[Session, Depends(get_db)]) -> list[InstrumentRead]:
    """List instruments together with their provider mapping status."""
    instruments = db.scalars(
        select(Instrument)
        .options(selectinload(Instrument.provider_mappings))
        .order_by(Instrument.id)
    ).all()
    return [_instrument_read(instrument) for instrument in instruments]


@router.get("/{instrument_id}/bars", response_model=BarsResponse)
def get_bars(
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
    timeframe: Timeframe = "1d",
    limit: int = Query(default=500, ge=1, le=5000),
) -> BarsResponse:
    """Return the most recent stored bars in ascending date order."""
    _require_instrument(db, instrument_id)
    rows = db.scalars(
        select(OHLCVBar)
        .where(
            OHLCVBar.instrument_id == instrument_id,
            OHLCVBar.timeframe == timeframe,
        )
        .order_by(OHLCVBar.bar_date.desc())
        .limit(limit)
    ).all()
    bars = [OHLCVBarRead.model_validate(row) for row in reversed(rows)]
    return BarsResponse(
        instrument_id=instrument_id,
        timeframe=timeframe,
        count=len(bars),
        bars=bars,
    )


@router.post("/{instrument_id}/sync", response_model=SyncResultRead)
def sync_instrument(
    request: Request,
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
    timeframe: Timeframe = "1d",
    refresh: bool = False,
) -> SyncResultRead:
    """Synchronize one instrument/timeframe, or serve a valid cache entry."""
    service = request.app.state.sync_service
    try:
        result = service.sync(
            db,
            instrument_id,
            timeframe,
            refresh=refresh,
        )
    except SyncError as exc:
        raise _sync_http_error(exc) from exc

    return SyncResultRead(
        instrument_id=result.instrument_id,
        timeframe=result.timeframe,
        provider_name=result.provider_name,
        provider_symbol=result.provider_symbol,
        cache_hit=result.cache_hit,
        inserted=result.inserted,
        updated=result.updated,
        last_bar_date=result.last_bar_date,
        fetched_at=result.fetched_at,
        data_delay_note=result.data_delay_note,
    )


@router.get("/{instrument_id}/sync-state", response_model=SyncStateRead)
def get_sync_state(
    request: Request,
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
    timeframe: Timeframe = "1d",
) -> SyncStateRead:
    """Return the latest sync outcome and cache validity for an instrument."""
    _require_instrument(db, instrument_id)
    state = db.get(SyncState, (instrument_id, timeframe))
    return SyncStateRead(
        instrument_id=instrument_id,
        timeframe=timeframe,
        last_status=state.last_status if state else None,
        last_fetched_at=state.last_fetched_at if state else None,
        last_bar_date=state.last_bar_date if state else None,
        last_error=state.last_error if state else None,
        data_delay_note=state.data_delay_note if state else None,
        cache_valid=request.app.state.sync_service.cache_valid(db, instrument_id, timeframe),
    )


@router.get(
    "/{instrument_id}/mappings",
    response_model=list[ProviderMappingRead],
)
def list_mappings(
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> list[ProviderMappingRead]:
    """List provider mappings and whether sync may use them."""
    instrument = _require_instrument(db, instrument_id)
    return [
        _mapping_read(mapping, instrument.is_active) for mapping in instrument.provider_mappings
    ]


@router.post(
    "/{instrument_id}/mappings/{provider_name}/verify",
    response_model=MappingVerificationRead,
)
def verify_provider_mapping(
    request: Request,
    instrument_id: int,
    provider_name: str,
    db: Annotated[Session, Depends(get_db)],
) -> MappingVerificationRead:
    """Verify or reject a provider symbol using provider metadata and sample data."""
    _require_instrument(db, instrument_id)
    try:
        result = verify_mapping(
            db,
            instrument_id,
            provider_name,
            request.app.state.market_data_provider,
        )
    except MappingNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return MappingVerificationRead(
        instrument_id=result.instrument_id,
        provider_name=result.provider_name,
        provider_symbol=result.provider_symbol,
        is_verified=result.is_verified,
        verified_at=result.verified_at,
        reason=result.reason,
    )


def _require_instrument(db: Session, instrument_id: int) -> Instrument:
    instrument = db.get(
        Instrument,
        instrument_id,
        options=(selectinload(Instrument.provider_mappings),),
    )
    if instrument is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Instrument {instrument_id} not found",
        )
    return instrument


def _instrument_read(instrument: Instrument) -> InstrumentRead:
    return InstrumentRead(
        id=instrument.id,
        symbol=instrument.symbol,
        exchange=instrument.exchange,
        currency=instrument.currency,
        asset_type=instrument.asset_type,
        name=instrument.name,
        timezone=instrument.timezone,
        is_active=instrument.is_active,
        provider_mappings=[
            _mapping_read(mapping, instrument.is_active) for mapping in instrument.provider_mappings
        ],
    )


def _mapping_read(
    mapping: InstrumentProviderMapping,
    instrument_active: bool,
) -> ProviderMappingRead:
    return ProviderMappingRead(
        provider_name=mapping.provider_name,
        provider_symbol=mapping.provider_symbol,
        is_verified=mapping.is_verified,
        verified_at=mapping.verified_at,
        is_sync_eligible=mapping.is_verified and instrument_active,
    )


def _sync_http_error(exc: SyncError) -> HTTPException:
    if isinstance(exc, SyncInstrumentNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(
        exc,
        (SyncInstrumentInactiveError, SyncMappingNotVerifiedError, SyncInProgressError),
    ):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, SyncValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    if isinstance(exc, SyncProviderError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))
