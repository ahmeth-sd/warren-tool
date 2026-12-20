"""Watchlist management service: CRUD, reorder, and search."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Instrument, WatchlistItem


class WatchlistItemNotFoundError(LookupError):
    """Raised when a watchlist item does not exist."""


class WatchlistDuplicateError(ValueError):
    """Raised when attempting to add an instrument already in the watchlist."""


class InstrumentNotFoundError(LookupError):
    """Raised when the requested instrument does not exist."""


@dataclass(frozen=True, slots=True)
class WatchlistEntry:
    """A watchlist item with its instrument eagerly loaded."""

    watchlist_item: WatchlistItem
    instrument: Instrument


def list_watchlist(session: Session) -> list[WatchlistEntry]:
    """Return all watchlist entries ordered by sort_order, with instruments loaded."""
    rows = (
        session.execute(
            select(WatchlistItem)
            .options(
                selectinload(WatchlistItem.instrument).selectinload(Instrument.provider_mappings)
            )
            .order_by(WatchlistItem.sort_order, WatchlistItem.id)
        )
        .scalars()
        .all()
    )
    return [WatchlistEntry(watchlist_item=row, instrument=row.instrument) for row in rows]


def get_watchlist_item(session: Session, instrument_id: int) -> WatchlistItem | None:
    """Return the watchlist item for an instrument, if it exists."""
    return session.scalar(select(WatchlistItem).where(WatchlistItem.instrument_id == instrument_id))


def add_to_watchlist(session: Session, instrument_id: int) -> WatchlistItem:
    """Add an instrument to the watchlist at the end."""
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise InstrumentNotFoundError(f"Instrument {instrument_id} not found")

    existing = get_watchlist_item(session, instrument_id)
    if existing is not None:
        raise WatchlistDuplicateError(f"Instrument {instrument_id} is already in the watchlist")

    # Append after the current maximum order so gaps or prior removals can
    # never cause a new item to collide with the tail of the list.
    max_order = session.scalar(select(func.max(WatchlistItem.sort_order)))
    next_order = 0 if max_order is None else max_order + 1

    item = WatchlistItem(instrument_id=instrument_id, sort_order=next_order)
    session.add(item)
    session.flush()
    return item


def remove_from_watchlist(session: Session, instrument_id: int) -> bool:
    """Remove an instrument from the watchlist. Returns True if removed."""
    item = get_watchlist_item(session, instrument_id)
    if item is None:
        return False
    session.delete(item)
    session.flush()
    return True


def reorder_watchlist(session: Session, items: list[tuple[int, int]]) -> None:
    """Atomically update sort_order for the complete watchlist.

    Args:
        items: List of (instrument_id, sort_order) tuples.  Every current
               watchlist item must be present exactly once and the orders must
               be the contiguous range ``0..n-1`` so the list never develops
               gaps or duplicates.
    """
    instrument_ids = [item[0] for item in items]
    if len(instrument_ids) != len(set(instrument_ids)):
        raise ValueError("Duplicate instrument_id values in reorder request")

    existing_ids = set(session.scalars(select(WatchlistItem.instrument_id)).all())
    requested_ids = set(instrument_ids)
    missing_from_watchlist = requested_ids - existing_ids
    if missing_from_watchlist:
        raise WatchlistItemNotFoundError(
            f"Instruments not in watchlist: {sorted(missing_from_watchlist)}"
        )
    omitted_ids = existing_ids - requested_ids
    if omitted_ids:
        raise ValueError(
            f"Reorder request must include every watchlist item; missing: {sorted(omitted_ids)}"
        )

    sort_orders = [item[1] for item in items]
    if len(sort_orders) != len(set(sort_orders)):
        raise ValueError("Duplicate sort_order values in reorder request")
    if sorted(sort_orders) != list(range(len(items))):
        raise ValueError("sort_order values must be a contiguous range starting at 0")

    rows = {
        row.instrument_id: row
        for row in session.scalars(
            select(WatchlistItem).where(WatchlistItem.instrument_id.in_(instrument_ids))
        ).all()
    }
    for instrument_id, sort_order in items:
        rows[instrument_id].sort_order = sort_order

    session.flush()


def search_instruments(
    session: Session,
    query: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[Instrument]:
    """Search instruments by symbol or name (case-insensitive)."""
    escaped = query.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    search_term = f"%{escaped}%"
    return list(
        session.scalars(
            select(Instrument)
            .options(selectinload(Instrument.provider_mappings))
            .where(
                Instrument.is_active,
                (Instrument.symbol.ilike(search_term, escape="\\"))
                | (Instrument.name.ilike(search_term, escape="\\")),
            )
            .order_by(Instrument.symbol)
            .limit(limit)
            .offset(offset)
        ).all()
    )


def search_instruments_with_watchlist_flag(
    session: Session,
    query: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[tuple[Instrument, bool]]:
    """Search instruments and include whether each is already in the watchlist."""
    instruments = search_instruments(session, query, limit=limit, offset=offset)
    if not instruments:
        return []

    instrument_ids = [i.id for i in instruments]
    watchlist_ids = set(
        session.scalars(
            select(WatchlistItem.instrument_id).where(
                WatchlistItem.instrument_id.in_(instrument_ids)
            )
        ).all()
    )

    return [(inst, inst.id in watchlist_ids) for inst in instruments]
