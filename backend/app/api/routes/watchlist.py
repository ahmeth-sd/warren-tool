"""Watchlist management endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas.watchlist import (
    InstrumentSearchResult,
    ProviderMappingRead,
    WatchlistItemCreate,
    WatchlistItemRead,
    WatchlistReorderRequest,
    WatchlistSummary,
)
from app.services.watchlist import (
    InstrumentNotFoundError,
    WatchlistDuplicateError,
    WatchlistEntry,
    WatchlistItemNotFoundError,
    add_to_watchlist,
    list_watchlist,
    remove_from_watchlist,
    reorder_watchlist,
    search_instruments_with_watchlist_flag,
)

router = APIRouter(prefix="/watchlist", tags=["watchlist"])


def _to_read(entry: WatchlistEntry) -> WatchlistItemRead:
    """Convert a WatchlistEntry to WatchlistItemRead."""
    inst = entry.instrument
    return WatchlistItemRead(
        id=entry.watchlist_item.id,
        instrument_id=entry.watchlist_item.instrument_id,
        sort_order=entry.watchlist_item.sort_order,
        created_at=entry.watchlist_item.created_at,
        symbol=inst.symbol,
        exchange=inst.exchange,
        currency=inst.currency,
        asset_type=inst.asset_type,
        name=inst.name,
        timezone=inst.timezone,
        is_active=inst.is_active,
        provider_mappings=[
            ProviderMappingRead(
                provider_name=m.provider_name,
                provider_symbol=m.provider_symbol,
                is_verified=m.is_verified,
                verified_at=m.verified_at,
                is_sync_eligible=m.is_verified and inst.is_active,
            )
            for m in inst.provider_mappings
        ],
    )


@router.get("", response_model=list[WatchlistItemRead])
def get_watchlist(db: Annotated[Session, Depends(get_db)]) -> list[WatchlistItemRead]:
    """Return all watchlist items with instrument details, ordered by sort_order."""
    entries = list_watchlist(db)
    return [_to_read(entry) for entry in entries]


@router.get("/summary", response_model=WatchlistSummary)
def get_watchlist_summary(db: Annotated[Session, Depends(get_db)]) -> WatchlistSummary:
    """Return watchlist summary statistics."""
    entries = list_watchlist(db)
    return WatchlistSummary(
        total_count=len(entries),
        active_count=sum(1 for e in entries if e.instrument.is_active),
    )


@router.post("", response_model=WatchlistItemRead, status_code=status.HTTP_201_CREATED)
def add_to_watchlist_endpoint(
    db: Annotated[Session, Depends(get_db)],
    body: WatchlistItemCreate,
) -> WatchlistItemRead:
    """Add an instrument to the watchlist."""
    try:
        item = add_to_watchlist(db, body.instrument_id)
    except InstrumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WatchlistDuplicateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    db.commit()
    # Refresh with instrument details to avoid expired relationships
    db.refresh(item, attribute_names=["instrument"])
    instrument = item.instrument
    # Load provider mappings
    db.refresh(instrument, attribute_names=["provider_mappings"])
    return _to_read(WatchlistEntry(watchlist_item=item, instrument=instrument))


@router.get("/search", response_model=list[InstrumentSearchResult])
def search_instruments_endpoint(
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str, Query(min_length=1, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[InstrumentSearchResult]:
    """Search instruments by symbol or name, with watchlist membership flag."""
    results = search_instruments_with_watchlist_flag(db, q, limit=limit, offset=offset)
    return [
        InstrumentSearchResult(
            id=inst.id,
            symbol=inst.symbol,
            exchange=inst.exchange,
            currency=inst.currency,
            asset_type=inst.asset_type,
            name=inst.name,
            timezone=inst.timezone,
            is_active=inst.is_active,
            is_in_watchlist=in_watchlist,
        )
        for inst, in_watchlist in results
    ]


@router.delete("/{instrument_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_from_watchlist_endpoint(
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> None:
    """Remove an instrument from the watchlist. Does not delete the instrument or its data."""
    removed = remove_from_watchlist(db, instrument_id)
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Instrument {instrument_id} is not in the watchlist",
        )
    db.commit()


@router.patch("/reorder")
def reorder_watchlist_endpoint(
    db: Annotated[Session, Depends(get_db)],
    body: WatchlistReorderRequest,
) -> dict[str, str]:
    """Bulk update watchlist sort_order. All current watchlist items must be included."""
    items = [(item.instrument_id, item.sort_order) for item in body.items]
    try:
        reorder_watchlist(db, items)
    except WatchlistItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    db.commit()
    return {"status": "reordered"}
