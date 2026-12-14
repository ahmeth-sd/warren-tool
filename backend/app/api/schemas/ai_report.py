"""Request/response schemas for AI report endpoints."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel


class AIReportCreateRequest(BaseModel):
    """Manual report generation request.  v1 supports daily reports only."""

    timeframe: Literal["1d"] = "1d"
    force: bool = False


class AIReportSummaryRead(BaseModel):
    """Lightweight archive row (no report body)."""

    id: int
    instrument_id: int
    timeframe: str
    as_of_bar_date: date
    currency: str
    headline: str
    model_name: str
    provider_name: str
    prompt_version: str
    schema_version: str
    created_at: datetime


class AIReportDetailRead(AIReportSummaryRead):
    """Full report including its verified input snapshot metadata."""

    data_source: str
    data_delay_note: str | None
    report_json: dict[str, Any]
    report_markdown: str
    input_snapshot_json: dict[str, Any]


class AIReportCreateResponse(BaseModel):
    """Created (201) or reused (200) report."""

    report: AIReportDetailRead
    reused: bool


class AIReportListRead(BaseModel):
    """Paginated archive listing."""

    items: list[AIReportSummaryRead]
    total: int
