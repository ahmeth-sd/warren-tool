"""Pydantic contracts for AI reports.

Two deliberately separate models:

``AIReportDraft``
    The schema handed to Gemini as ``response_schema``.  It contains **no**
    defaults, no ``const``, and no string-length constraints because Gemini's
    structured-output grammar ignores ``minLength``/``maxLength`` and does not
    guarantee ``default``/``const`` handling.  Every business field is
    required, so the model must always emit it.

``AIReportContent``
    The trusted application contract used for validation, storage, and
    markdown rendering.  It adds literals, defaults, length bounds, and list
    bounds that are enforced by the backend.

The stored ``report_json`` always uses ``AIReportContent``.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

REPORT_SCHEMA_VERSION = "1.0.0"

TrendDirection = Literal["up", "down", "sideways", "unclear"]
MomentumDirection = Literal["strengthening", "weakening", "mixed", "unclear"]
VolatilityRegime = Literal["low", "normal", "elevated", "unclear"]
PriceReferenceKind = Literal["support", "resistance", "last_close", "indicator"]


class EvidenceItemDraft(BaseModel):
    """One qualitative signal with a short title and explanation (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    title: str
    detail: str


class PriceReferenceDraft(BaseModel):
    """A price/indicator reference the model claims to read from the snapshot."""

    model_config = ConfigDict(extra="forbid")

    level: float
    kind: PriceReferenceKind
    label: str


class TrendDraft(BaseModel):
    """Trend assessment (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    direction: TrendDirection
    summary: str
    evidence: list[EvidenceItemDraft] = Field(max_length=5)


class MomentumDraft(BaseModel):
    """Momentum assessment (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    direction: MomentumDirection
    summary: str
    evidence: list[EvidenceItemDraft] = Field(max_length=5)


class VolatilityDraft(BaseModel):
    """Volatility assessment (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    regime: VolatilityRegime
    summary: str
    evidence: list[EvidenceItemDraft] = Field(max_length=5)


class SupportResistanceDraft(BaseModel):
    """Support/resistance reading (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    key_supports: list[PriceReferenceDraft] = Field(max_length=3)
    key_resistances: list[PriceReferenceDraft] = Field(max_length=3)


class ScenarioDraft(BaseModel):
    """One conditional scenario (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    condition: str
    expected_behavior: str
    invalidation: str | None


class AIReportDraft(BaseModel):
    """Gemini response schema.  All fields are required and default-free."""

    model_config = ConfigDict(extra="forbid")

    as_of_bar_date: date
    headline: str
    overall_view: str
    trend: TrendDraft
    momentum: MomentumDraft
    volatility: VolatilityDraft
    support_resistance: SupportResistanceDraft
    positive_signals: list[EvidenceItemDraft] = Field(max_length=6)
    risks: list[EvidenceItemDraft] = Field(max_length=6)
    conflicting_signals: list[EvidenceItemDraft] = Field(max_length=4)
    scenarios: list[ScenarioDraft] = Field(min_length=2, max_length=3)
    conclusion: str
    data_limitations: str | None


class EvidenceItem(BaseModel):
    """Stored qualitative signal with length bounds."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=140)
    detail: str = Field(min_length=10, max_length=700)


class PriceReference(BaseModel):
    """Stored price/indicator reference."""

    model_config = ConfigDict(extra="forbid")

    level: float
    kind: PriceReferenceKind
    label: str = Field(min_length=2, max_length=120)


class Trend(BaseModel):
    """Stored trend assessment."""

    model_config = ConfigDict(extra="forbid")

    direction: TrendDirection
    summary: str = Field(min_length=20, max_length=1200)
    evidence: list[EvidenceItem] = Field(max_length=5)


class Momentum(BaseModel):
    """Stored momentum assessment."""

    model_config = ConfigDict(extra="forbid")

    direction: MomentumDirection
    summary: str = Field(min_length=20, max_length=1200)
    evidence: list[EvidenceItem] = Field(max_length=5)


class Volatility(BaseModel):
    """Stored volatility assessment."""

    model_config = ConfigDict(extra="forbid")

    regime: VolatilityRegime
    summary: str = Field(min_length=20, max_length=1200)
    evidence: list[EvidenceItem] = Field(max_length=5)


class SupportResistanceAssessment(BaseModel):
    """Stored support/resistance reading."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=20, max_length=1200)
    key_supports: list[PriceReference] = Field(default_factory=list, max_length=3)
    key_resistances: list[PriceReference] = Field(default_factory=list, max_length=3)


class Scenario(BaseModel):
    """Stored conditional scenario."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=3, max_length=100)
    condition: str = Field(min_length=10, max_length=500)
    expected_behavior: str = Field(min_length=10, max_length=700)
    invalidation: str | None = Field(default=None, max_length=400)


class AIReportContent(BaseModel):
    """Validated report content that is persisted in ``ai_reports.report_json``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0.0"] = REPORT_SCHEMA_VERSION
    language: Literal["tr"] = "tr"
    as_of_bar_date: date
    headline: str = Field(min_length=10, max_length=180)
    overall_view: str = Field(min_length=20, max_length=1500)
    trend: Trend
    momentum: Momentum
    volatility: Volatility
    support_resistance: SupportResistanceAssessment
    positive_signals: list[EvidenceItem] = Field(default_factory=list, max_length=6)
    risks: list[EvidenceItem] = Field(default_factory=list, max_length=6)
    conflicting_signals: list[EvidenceItem] = Field(default_factory=list, max_length=4)
    scenarios: list[Scenario] = Field(min_length=2, max_length=3)
    conclusion: str = Field(min_length=20, max_length=1500)
    data_limitations: str | None = Field(default=None, max_length=800)
