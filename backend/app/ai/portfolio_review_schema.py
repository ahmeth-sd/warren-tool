"""Pydantic contracts for the M9.2 approved portfolio review report.

This is a separate AI report contract from M4.1; it never reuses the technical
analysis report schema.  The draft model is the structured-output contract
handed to the provider (all business fields required, no defaults/consts).
The stored content model adds app-side bounds, version and language markers.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

PORTFOLIO_REVIEW_SCHEMA_VERSION = "1.0.0"
PORTFOLIO_REVIEW_LANGUAGE = "tr"

OptionalFieldName = Literal[
    "objectives",
    "constraints",
    "thesis",
    "expectation",
    "change_reason",
]
InformationGap = Annotated[str, Field(min_length=10, max_length=300)]


class PortfolioReviewDraft(BaseModel):
    """Provider response schema for M9.2 (required, default-free fields)."""

    model_config = ConfigDict(extra="forbid")

    headline: str
    executive_summary: str
    portfolio_observations: str
    profile_considerations: str
    decision_context: str
    information_gaps: list[str] = Field(max_length=5)
    limitations: str | None


class PortfolioReviewContent(BaseModel):
    """Validated M9.2 report content stored in ``report_json``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0.0"] = PORTFOLIO_REVIEW_SCHEMA_VERSION
    language: Literal["tr"] = PORTFOLIO_REVIEW_LANGUAGE
    headline: str = Field(min_length=10, max_length=180)
    executive_summary: str = Field(min_length=60, max_length=1200)
    portfolio_observations: str = Field(min_length=40, max_length=1500)
    profile_considerations: str = Field(min_length=40, max_length=1200)
    decision_context: str = Field(min_length=40, max_length=1200)
    information_gaps: list[InformationGap] = Field(max_length=5)
    limitations: str | None = Field(default=None, max_length=1000)


__all__ = [
    "InformationGap",
    "OptionalFieldName",
    "PORTFOLIO_REVIEW_LANGUAGE",
    "PORTFOLIO_REVIEW_SCHEMA_VERSION",
    "PortfolioReviewContent",
    "PortfolioReviewDraft",
]
