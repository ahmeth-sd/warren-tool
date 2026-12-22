"""Pydantic schemas for the M9.2 approved portfolio review API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ReviewCurrency = Literal["TRY", "USD", "EUR"]
OptionalFieldName = Literal[
    "objectives",
    "constraints",
    "thesis",
    "expectation",
    "change_reason",
]


class PortfolioReviewPreviewRequest(BaseModel):
    reporting_currency: ReviewCurrency = "TRY"
    include_absolute_amounts: bool = False
    included_optional_fields: list[OptionalFieldName] = Field(default_factory=list)


class PortfolioReviewGenerateRequest(PortfolioReviewPreviewRequest):
    consent: bool = False
    payload_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    force: bool = False


class PortfolioReviewPreviewRead(BaseModel):
    reporting_currency: str
    include_absolute_amounts: bool
    included_optional_fields: list[str]
    included_fields: list[str]
    excluded_fields: list[str]
    payload_hash: str
    payload: dict[str, Any]
    profile_revision_id: int | None
    decision_revision_ids: list[int]
    decisions_truncated: bool
    decisions_total_open: int


class PortfolioReviewSummaryRead(BaseModel):
    id: int
    reporting_currency: str
    headline: str
    provider_name: str
    model_name: str
    prompt_version: str
    schema_version: str
    consent_confirmed_at: datetime
    created_at: datetime


class PortfolioReviewDetailRead(PortfolioReviewSummaryRead):
    profile_revision_id: int | None
    decision_revision_ids: list[int]
    included_optional_fields: list[str]
    include_absolute_amounts: bool
    payload_hash: str
    input_snapshot_json: dict[str, Any]
    report_json: dict[str, Any]
    report_markdown: str


class PortfolioReviewCreateResponse(BaseModel):
    report: PortfolioReviewDetailRead
    reused: bool


class PortfolioReviewListRead(BaseModel):
    items: list[PortfolioReviewSummaryRead]
    total: int
