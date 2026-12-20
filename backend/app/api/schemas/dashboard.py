"""Pydantic schemas for the M7 dashboard bulk endpoint and sync operations."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field

from app.analysis.snapshot import TechnicalAnalysisSnapshot


class SyncStateSummary(BaseModel):
    """Summary of sync state for one timeframe."""

    timeframe: str
    last_status: str | None
    last_fetched_at: datetime | None
    last_bar_date: date | None
    last_bar_complete: bool | None
    data_delay_note: str | None
    cache_valid: bool
    last_error: str | None = None


class AIReportSummary(BaseModel):
    """Summary of the latest AI report for an instrument."""

    id: int
    as_of_bar_date: date
    created_at: datetime
    headline: str
    schema_version: str
    model_name: str
    provider_name: str
    timeframe: str = "1d"
    is_legacy: bool = False


class DashboardLatestAIReport(AIReportSummary):
    """Latest generated AI report across the workspace, with its instrument."""

    instrument_id: int
    symbol: str
    name: str


class TrendClassification(StrEnum):
    """Daily or weekly trend classification."""

    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    INSUFFICIENT_DATA = "insufficient_data"


class DataStatus(StrEnum):
    """Data freshness/completeness status."""

    CURRENT = "current"
    PARTIAL = "partial"
    STALE = "stale"
    MISSING = "missing"
    ERROR = "error"


class DashboardInstrument(BaseModel):
    """Watchlist instrument with all dashboard-relevant data."""

    instrument_id: int
    symbol: str
    exchange: str
    currency: str
    asset_type: str
    name: str
    timezone: str
    is_active: bool
    sort_order: int

    # Last completed price
    last_close: float | None
    last_close_date: date | None

    # Daily (1d) analysis
    daily_snapshot: TechnicalAnalysisSnapshot | None = None
    daily_trend: TrendClassification = TrendClassification.INSUFFICIENT_DATA
    daily_data_status: DataStatus = DataStatus.MISSING
    daily_data_age_days: int | None = None

    # Weekly (1wk) analysis
    weekly_snapshot: TechnicalAnalysisSnapshot | None = None
    weekly_trend: TrendClassification = TrendClassification.INSUFFICIENT_DATA
    weekly_data_status: DataStatus = DataStatus.MISSING
    weekly_data_age_days: int | None = None

    # Data source/latest sync convenience fields (details remain in sync_states)
    data_source: str | None = None
    last_sync_at: datetime | None = None
    last_sync_status: str | None = None

    # Sync state (per timeframe)
    sync_states: list[SyncStateSummary] = Field(default_factory=list)

    # Latest AI report
    latest_ai_report: AIReportSummary | None = None

    # Stable warning codes for UI translation/testing
    warnings: list[str] = Field(default_factory=list)


class DashboardSummary(BaseModel):
    """Summary statistics for the dashboard header."""

    total_instruments: int
    daily_positive: int
    daily_neutral: int
    daily_negative: int
    daily_insufficient: int
    weekly_positive: int
    weekly_neutral: int
    weekly_negative: int
    weekly_insufficient: int
    data_issues_count: int
    stale_or_missing_count: int = 0
    last_successful_sync: datetime | None
    latest_ai_report: DashboardLatestAIReport | None = None


class DashboardResponse(BaseModel):
    """Full dashboard response."""

    summary: DashboardSummary
    instruments: list[DashboardInstrument]
    generated_at: datetime


class BulkSyncRequest(BaseModel):
    """Request to sync multiple instruments."""

    timeframe: Annotated[str, Field(pattern="^(1d|1wk)$")] = "1d"
    instrument_ids: list[Annotated[int, Field(ge=1)]] | None = None


class BulkSyncItemResult(BaseModel):
    """Result of syncing one instrument."""

    instrument_id: int
    symbol: str
    success: bool
    timeframe: str
    inserted: int = 0
    updated: int = 0
    last_bar_date: date | None = None
    last_bar_complete: bool | None = None
    fetched_at: datetime | None = None
    data_delay_note: str | None = None
    error: str | None = None
    cache_hit: bool = False


class BulkSyncResponse(BaseModel):
    """Response for bulk sync operation."""

    timeframe: str
    results: list[BulkSyncItemResult]
    started_at: datetime
    completed_at: datetime
