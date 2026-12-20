"""Pydantic schemas for watchlist management endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class ProviderMappingRead(BaseModel):
    """Provider mapping summary for watchlist display."""

    provider_name: str
    provider_symbol: str
    is_verified: bool
    verified_at: datetime | None
    is_sync_eligible: bool


class WatchlistItemRead(BaseModel):
    """A watchlist entry with its instrument details."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    instrument_id: int
    sort_order: int
    created_at: datetime
    symbol: str
    exchange: str
    currency: str
    asset_type: str
    name: str
    timezone: str
    is_active: bool
    provider_mappings: list[ProviderMappingRead]


class WatchlistItemCreate(BaseModel):
    """Request to add an instrument to the watchlist."""

    instrument_id: Annotated[int, Field(ge=1)]


class WatchlistReorderItem(BaseModel):
    """Single item in a reorder request."""

    instrument_id: Annotated[int, Field(ge=1)]
    sort_order: Annotated[int, Field(ge=0)]


class WatchlistReorderRequest(BaseModel):
    """Bulk reorder request. All items must be provided."""

    items: list[WatchlistReorderItem]


class InstrumentSearchResult(BaseModel):
    """Instrument search result for adding to watchlist."""

    id: int
    symbol: str
    exchange: str
    currency: str
    asset_type: str
    name: str
    timezone: str
    is_active: bool
    is_in_watchlist: bool


class WatchlistSummary(BaseModel):
    """Summary statistics for the watchlist."""

    total_count: int
    active_count: int
