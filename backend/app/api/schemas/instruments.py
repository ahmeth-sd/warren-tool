"""Pydantic response schemas for instrument and market data endpoints."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.providers.base import Timeframe


class ProviderMappingRead(BaseModel):
    provider_name: str
    provider_symbol: str
    is_verified: bool
    verified_at: datetime | None
    is_sync_eligible: bool


class InstrumentRead(BaseModel):
    id: int
    symbol: str
    exchange: str
    currency: str
    asset_type: str
    name: str
    timezone: str
    is_active: bool
    provider_mappings: list[ProviderMappingRead]


class OHLCVBarRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bar_date: date
    bar_timestamp: str
    open: float
    high: float
    low: float
    close: float
    adj_close: float | None
    volume: int
    source_provider: str
    fetched_at: datetime


class BarsResponse(BaseModel):
    instrument_id: int
    timeframe: Timeframe
    count: int
    bars: list[OHLCVBarRead]


class SyncResultRead(BaseModel):
    status: Literal["success"] = "success"
    instrument_id: int
    timeframe: Timeframe
    provider_name: str
    provider_symbol: str
    cache_hit: bool
    inserted: int
    updated: int
    last_bar_date: date | None
    last_bar_timestamp: str | None = None
    last_bar_complete: bool | None = None
    fetched_at: datetime | None
    data_delay_note: str | None


class SyncStateRead(BaseModel):
    instrument_id: int
    timeframe: Timeframe
    last_status: str | None
    last_fetched_at: datetime | None
    last_bar_date: date | None
    last_bar_timestamp: str | None = None
    last_bar_complete: bool | None = None
    last_error: str | None
    data_delay_note: str | None
    cache_valid: bool


class InstrumentTimeframeRead(BaseModel):
    timeframe: Timeframe
    label: str
    is_intraday: bool
    bar_count: int
    first_bar_date: date | None
    first_bar_timestamp: datetime | None
    as_of_bar_date: date | None
    as_of_bar_timestamp: datetime | None
    last_bar_complete: bool | None
    incomplete_bar_count: int
    timezone: str
    data_delay_note: str | None


class MappingVerificationRead(BaseModel):
    instrument_id: int
    provider_name: str
    provider_symbol: str
    is_verified: bool
    verified_at: datetime | None
    reason: str | None
